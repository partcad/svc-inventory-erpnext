#
# svc-inventory-erpnext, 2026
#
# Licensed under Apache License, Version 2.0.
#
"""ERPNext as two PartCAD suppliers: the stock it keeps, and the suppliers it buys from.

One script serves both of the package's providers, 'stock' and 'purchasing',
told apart by their 'role'. What the two answer is PartCAD's to say, with
'partcad_inventory' - its toolkit for inventory systems, in the globals of every
plugin it runs - and what this says is how ERPNext is asked, over the REST API every Frappe site has
(https://docs.frappe.io/framework/user/en/api/rest), with an API key and secret
of the user's own.

An item is found by the number one of its suppliers has for it (the item's
"Supplier Items"), by a manufacturer's ("Item Manufacturer"), or, with 'erpnext'
as the vendor, by its item code.

A price is the one ERPNext itself puts into a purchase order: the supplier's
price list, its Item Prices and the Pricing Rules over them, asked of the same
methods its own form asks. Where there is no price it is what was last paid, as
in that form.

    GET  /api/resource/<DocType>          items, bins, warehouses, companies
    GET  /api/method/erpnext.accounts.party.get_party_details
    POST /api/method/erpnext.stock.get_item_details.get_item_details
    POST /api/resource/Stock Entry        an order from stock: a Material Issue
    POST /api/resource/Purchase Order     an order from a supplier
"""

import json
import time
import urllib.parse

i = partcad_inventory  # noqa: F821 - PartCAD's, in every plugin's globals

# What of a bin is spoken for. 'reserved_stock' is of the same orders again, held harder.
RESERVED = (
    "reserved_qty",
    "reserved_qty_for_production",
    "reserved_qty_for_sub_contract",
    "reserved_qty_for_production_plan",
)

# What a price is made of, by the names a purchase order's line has for it.
RATES = (
    "price_list_rate",
    "margin_type",
    "margin_rate_or_amount",
    "discount_percentage",
    "discount_amount",
    "pricing_rules",
)


class ERPNext(i.Inventory):
    NAME = "erpnext"
    TITLE = "ERPNext"
    URL = "https://erpnext.com"
    CREDENTIALS = {"url": "ERPNEXT_URL", "api_key": "ERPNEXT_API_KEY", "api_secret": "ERPNEXT_API_SECRET"}
    PAGES = ("api", "app", "desk")
    LOGIN_PAGE = "https://docs.frappe.io/framework/user/en/api/rest"
    LOGIN_INSTRUCTIONS = (
        "ERPNext takes an API key and secret of a user's: open the user (your own, or one made for this), Settings > "
        "API Access > Generate Keys, and copy both - the secret is shown once. The user needs the roles Stock User, "
        "to take from stock, and Purchase User, to order. 'url' is where you open ERPNext, such as "
        "https://example.frappe.cloud."
    )
    TAKE = ("to issue from ERPNext's stock", "issued from ERPNext's stock")

    def headers(self):
        return {"Authorization": "token %s:%s" % (self.said["api_key"], self.said["api_secret"])}

    def explain(self, body):
        """Frappe says what went wrong as messages for its page, each one JSON in a JSON list."""
        if isinstance(body, dict) and body.get("_server_messages"):
            try:
                return "; ".join(str(json.loads(said).get("message")) for said in json.loads(body["_server_messages"]))
            except (ValueError, AttributeError, TypeError):
                pass
        if isinstance(body, dict) and (body.get("exception") or body.get("exc_type")):
            return str(body.get("exception") or body["exc_type"])
        return super().explain(body)

    def list(self, doctype, what, fields, *filters):
        query = {
            "fields": json.dumps(fields),
            "filters": json.dumps([list(one) for one in filters]),
            "limit_page_length": 0,
        }
        return self.read("/api/resource/" + urllib.parse.quote(doctype), what, query)["data"]

    def document(self, doctype, name):
        path = "/api/resource/%s/%s" % (urllib.parse.quote(doctype), urllib.parse.quote(name, safe=""))
        return self.read(path, "%s %s" % (doctype.lower(), name))["data"]

    def call(self, method, what, **arguments):
        """What a method of ERPNext's answers. Only for one that reads: it may be sent again."""
        return self.read("/api/method/" + method, what, data=arguments).get("message") or {}

    def desk(self, doctype, name):
        return "%s/app/%s/%s" % (self.base, doctype.lower().replace(" ", "-"), urllib.parse.quote(name, safe=""))

    def home(self):
        """The list of items: the address itself can be the company's website. Nothing while there is no address."""
        return self.base and self.base + "/app/item"

    # -- whose --

    def company(self):
        """The Company to order and count stock for: the one that is set, or the only one there is."""
        rows = self.list("Company", "the companies", ["name", "default_currency"])
        said = str(self.parameter("company")).strip()
        for row in rows:
            if len(rows) == 1 and not said or i.same_number(row["name"], said):
                return row
        names = "', '".join(row["name"] for row in rows)
        if said:
            raise i.SiteError("erpnext: ERPNext has no company '%s', only '%s'" % (said, names))
        raise i.SiteError("erpnext: set 'company' to the one this is for: '%s'" % names)

    # -- which item it is --

    def item_of(self, name):
        item = self.document("Item", name)
        return i.Item(item["name"], item["name"], item.get("item_name"), self.desk("Item", item["name"]), doc=item)

    def made_by(self, line):
        """The items a manufacturer's part number is of."""
        rows = self.list(
            "Item Manufacturer",
            "who makes %s" % line.sku,
            ["item_code", "manufacturer", "manufacturer_part_no"],
            ("manufacturer_part_no", "=", line.sku),
        )
        return [
            row["item_code"]
            for row in rows
            if i.same_number(row["manufacturer_part_no"], line.sku) and i.same_maker(line.vendor, row["manufacturer"])
        ]

    def sold_as(self, line):
        """[(item, the row of its "Supplier Items")] a supplier's part number is of."""
        names = self.list(
            "Item", "who sells %s" % line.sku, ["name"], ("Item Supplier", "supplier_part_no", "=", line.sku)
        )
        return [
            (item, row)
            for item in (self.item_of(name) for name in sorted({row["name"] for row in names}))
            for row in item.extra["doc"].get("supplier_items") or []
            if i.same_number(row.get("supplier_part_no"), line.sku) and self.is_supplier(line.vendor, row["supplier"])
        ]

    def is_supplier(self, vendor, supplier):
        """A supplier's id can be a number of its own, and its name what a person knows it by."""
        return i.same_maker(vendor, supplier) or i.same_maker(vendor, self.supplier(supplier).get("supplier_name"))

    def supplier(self, name):
        return self.document("Supplier", name)

    def find_items(self, line):
        if self.is_own(line.vendor):
            names = [row["name"] for row in self.list("Item", "item %s" % line.sku, ["name"], ("name", "=", line.sku))]
            return [self.item_of(name) for name in names]
        sold = {item.id: item for item, _ in self.sold_as(line)}
        return list(sold.values()) or [self.item_of(name) for name in sorted(set(self.made_by(line)))]

    # -- stock --

    def warehouses(self):
        """{name: row} of where there is something to take from: of the company, and under 'location'."""
        company = self.company()["name"]
        rows = self.list(
            "Warehouse",
            "the warehouses",
            ["name", "warehouse_name", "is_group", "disabled", "lft", "rgt", "warehouse_type"],
            ("company", "=", company),
        )
        within = None
        if self.location:
            for key in ("name", "warehouse_name"):
                within = next((row for row in rows if i.same_number(row[key], self.location)), within)
            if within is None:
                raise i.SiteError("erpnext: %s has no warehouse '%s'" % (company, self.location))
        return {
            row["name"]: row
            for row in rows
            if not row["is_group"]
            and not row["disabled"]
            and row["warehouse_type"] != "Transit"
            and (within is None or within["lft"] <= row["lft"] and row["rgt"] <= within["rgt"])
        }

    def lots(self, item):
        if item.extra["doc"].get("has_serial_no"):
            item.why_not = "it has serial numbers, and which to take is for a person to say"
            return []
        warehouses = self.warehouses()
        currency = self.company()["default_currency"]
        lots = []
        for bin_ in self.list("Bin", "the stock of %s" % item.number, ["*"], ("item_code", "=", item.id)):
            if bin_["warehouse"] not in warehouses:
                continue
            reserved = sum(i.decimal(bin_.get(name)) or 0 for name in RESERVED)
            reserved = max(reserved, i.decimal(bin_.get("reserved_stock")) or 0)
            lots.append(
                i.Lot(
                    bin_["warehouse"],
                    (i.decimal(bin_["actual_qty"]) or 0) - reserved,
                    # 0 is what stock received without a price is valued at: nobody's price.
                    i.decimal(bin_.get("valuation_rate")) or None,
                    currency,
                    bin_["warehouse"],
                )
            )
        # From where there is most, so that it is taken from as few places as can be.
        return sorted(lots, key=lambda lot: (-lot.quantity, lot.id))

    def take(self, picks, marker):
        made = self.write(
            "POST",
            "/api/resource/Stock%20Entry",
            "a stock entry",
            {
                "stock_entry_type": "Material Issue",
                "company": self.company()["name"],
                "remarks": "%s: taken by 'pc supply order'" % marker,
                "items": [
                    {
                        "item_code": pick.item.id,
                        "s_warehouse": lot.id,
                        "qty": i.number(quantity),
                        "uom": pick.item.extra["doc"]["stock_uom"],
                        "stock_uom": pick.item.extra["doc"]["stock_uom"],
                        "conversion_factor": 1,
                    }
                    for pick in picks
                    for lot, quantity in pick.taken
                ],
                # Submitted as it is made: ERPNext takes all of it, or refuses and keeps none.
                "docstatus": 1,
            },
        )["data"]
        return [i.Placed(made["name"], made["name"], self.desk("Stock Entry", made["name"]))]

    # -- purchasing --

    def offers(self, line):
        company = self.company()
        if self.is_own(line.vendor):
            rows = [
                (item, row) for item in self.find_items(line) for row in item.extra["doc"].get("supplier_items") or []
            ]
        else:
            rows = self.sold_as(line)
            if not rows:
                rows = [
                    (item, row)
                    for item in (self.item_of(name) for name in sorted(set(self.made_by(line))))
                    for row in item.extra["doc"].get("supplier_items") or []
                ]
        found = []
        for item, row in rows:
            doc, supplier = item.extra["doc"], self.supplier(row["supplier"])
            if doc.get("disabled") or not doc.get("is_purchase_item") or supplier.get("disabled"):
                continue
            unit = doc.get("purchase_uom") or doc["stock_uom"]
            sizes = {size["uom"]: size["conversion_factor"] for size in doc.get("uoms") or []}
            pack = i.decimal(sizes.get(unit)) or i.decimal(1)
            defaults = [d.get("default_supplier") for d in doc.get("item_defaults") or []]
            offer = i.Offer(
                row["name"],
                item,
                supplier["name"],
                supplier.get("supplier_name") or supplier["name"],
                row.get("supplier_part_no") or item.number,
                pack=pack,
                minimum=(i.decimal(doc.get("min_order_qty")) or 0) / pack,
                preferred=supplier["name"] in defaults,
                unit=unit,
            )
            self.price(offer, offer.quantity_for(line), company)
            found.append(offer)
        return found

    def price(self, offer, quantity, company):
        """Set what the offer costs at this quantity: a Pricing Rule can say another at another."""
        terms = self.terms(offer.vendor_id, company)
        said = self.call(
            "erpnext.stock.get_item_details.get_item_details",
            "the price of %s" % offer.item.number,
            # 'ctx' is what 'args' is called from ERPNext 16 on; each passes the other over.
            **{
                name: dict(
                    terms,
                    doctype="Purchase Order",
                    item_code=offer.item.id,
                    supplier=offer.vendor_id,
                    company=company["name"],
                    price_list=terms["buying_price_list"],
                    transaction_date=time.strftime("%Y-%m-%d"),
                    qty=quantity,
                    uom=offer.extra["unit"],
                )
                for name in ("args", "ctx")
            },
        )
        listed = i.decimal(said.get("price_list_rate"))
        if not listed:
            return
        margin = i.decimal(said.get("margin_rate_or_amount")) or 0
        rate = listed + (listed * margin / 100 if said.get("margin_type") == "Percentage" else margin)
        percent, amount = i.decimal(said.get("discount_percentage")), i.decimal(said.get("discount_amount"))
        rate = rate * (100 - percent) / 100 if percent else rate - (amount or 0)
        # ERPNext rounds a rate to the site's "Currency Precision", which only its
        # administrators can read: two digits, unless prices here have more.
        digits = max(2, -listed.normalize().as_tuple().exponent)
        rate = i.rounded(rate, digits)
        offer.breaks = [(i.decimal(0), rate)]
        # What its form would send with the order: the rate, and how the rules came to it.
        offer.extra["rates"] = {name: said[name] for name in RATES if said.get(name)}
        offer.currency = terms["currency"]
        offer.decimals = digits

    def terms(self, supplier, company):
        """The price list and currency ERPNext buys from a supplier in, as its purchase order form has them."""
        party = self.call(
            "erpnext.accounts.party.get_party_details",
            "the terms of %s" % supplier,
            party=supplier,
            party_type="Supplier",
            company=company["name"],
            doctype="Purchase Order",
        )
        currency = party.get("currency") or company["default_currency"]
        prices = party.get("buying_price_list") or "Standard Buying"
        listed = self.document("Price List", prices).get("currency") or currency
        to_company = self.exchange(currency, company["default_currency"])
        return {
            "currency": currency,
            "conversion_rate": to_company,
            "buying_price_list": prices,
            "price_list_currency": listed,
            "plc_conversion_rate": (
                to_company if listed == currency else self.exchange(listed, company["default_currency"])
            ),
        }

    def exchange(self, currency, to):
        if currency == to:
            return 1
        rate = self.call(
            "erpnext.setup.utils.get_exchange_rate",
            "the exchange rate of %s to %s" % (currency, to),
            from_currency=currency,
            to_currency=to,
            args="for_buying",
        )
        if not i.decimal(rate or None):
            raise i.SiteError("erpnext: ERPNext has no exchange rate from %s to %s" % (currency, to))
        return rate

    def draft(self, vendor_id, buys, marker):
        company = self.company()
        terms = self.terms(vendor_id, company)
        today = time.strftime("%Y-%m-%d")
        made = self.write(
            "POST",
            "/api/resource/Purchase%20Order",
            "a purchase order to %s" % buys[0].offer.vendor,
            dict(
                terms,
                supplier=vendor_id,
                company=company["name"],
                # The one field of an order that is searched and is not printed for the supplier.
                title="%s: %s" % (marker, buys[0].offer.vendor),
                transaction_date=today,
                schedule_date=today,
                items=[
                    {
                        "item_code": buy.offer.item.id,
                        "qty": buy.quantity,
                        "uom": buy.offer.extra["unit"],
                        "conversion_factor": i.number(buy.offer.pack),
                        "schedule_date": today,
                        # With the discount apart: a Pricing Rule is applied again to what has none.
                        **buy.offer.extra["rates"],
                        "rate": float(buy.unit),
                    }
                    for buy in buys
                ],
            ),
        )["data"]
        return i.Placed(
            made["name"], made["name"], self.desk("Purchase Order", made["name"]), made["total"], made["currency"]
        )

    def place(self, placed):
        path = "/api/resource/Purchase%20Order/" + urllib.parse.quote(placed.id, safe="")
        self.write("PUT", path, "submitting %s" % placed.reference, {"docstatus": 1})

    def ordered(self, marker):
        doctype, field = ("Purchase Order", "title") if self.role == i.PURCHASING else ("Stock Entry", "remarks")
        rows = self.list(doctype, "what was ordered", ["name", field], (field, "like", "%" + marker + "%"))
        return [row["name"] for row in rows]

    # -- logging in --

    def asks(self):
        return {
            "url": ("The address of your ERPNext, such as https://example.frappe.cloud", False),
            "api_key": ("The API key of your ERPNext user", False),
            "api_secret": ("Its API secret", True),
        }

    def token_page(self, base):
        return base + "/app/user-profile"

    def account(self):
        return "%s at %s" % (self.read("/api/method/frappe.auth.get_logged_user", "who you are")["message"], self.base)


# Last, so that everything above is defined when PartCAD runs this.
if __name__ in ("login", "avail", "quote", "caps", "order", "open"):
    output = i.serve(ERPNext)
