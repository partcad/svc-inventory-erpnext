#
# svc-inventory-erpnext, 2026
#
# Licensed under Apache License, Version 2.0.
#
"""Tests of the ERPNext plugin against a stand-in for ERPNext.

It keeps documents and answers in the shapes ERPNext 15 does - which is what the
plugin was run against by hand, pricing rules and all. Nothing here touches the
network.
"""

import json
from urllib.parse import unquote

import pytest

URL = "https://erp.example.com"
WHO = {"url": URL + "/app/home", "api_key": "key", "api_secret": "secret"}
STOCK = dict(WHO, role="stock")
BUY = dict(WHO, role="purchasing")


def _item(name, sold, **more):
    # [(supplier, its number)]
    sellers = [{"name": "%s-%d" % (name, n), "supplier": s, "supplier_part_no": p} for n, (s, p) in enumerate(sold)]
    item = {"name": name, "item_name": name, "stock_uom": "Nos", "purchase_uom": None, "is_purchase_item": 1}
    return dict(item, disabled=0, has_serial_no=0, min_order_qty=0, uoms=[], supplier_items=sellers, **more)


def _warehouse(name, left, right, **more):
    row = {"name": name + " - AC", "warehouse_name": name, "is_group": 0, "disabled": 0, "lft": left, "rgt": right}
    return dict(row, warehouse_type="", company="Acme", **more)


class ERPNext:
    """What ERPNext answers, and what it keeps."""

    def __init__(self):
        hundred = {"uoms": [{"uom": "Nos", "conversion_factor": 1}, {"uom": "Pack", "conversion_factor": 100}]}
        screw = _item("SCR-M3-8", [("McMaster-Carr", "91290A113")])
        screw.update(hundred, purchase_uom="Pack")
        chip = _item("IC-LM358", [("SUP-0002", "296-1014-1-ND")])
        scale = _item("SCALE", [])
        scale["has_serial_no"] = 1
        self.docs = {
            "Company": [{"name": "Acme", "default_currency": "USD"}],
            "Item": [screw, chip, scale],
            "Supplier": [
                {"name": "McMaster-Carr", "supplier_name": "McMaster-Carr", "disabled": 0},
                {"name": "SUP-0002", "supplier_name": "DigiKey Electronics", "disabled": 0},
            ],
            "Item Manufacturer": [
                {"item_code": "IC-LM358", "manufacturer": "Texas Instruments", "manufacturer_part_no": "LM358DR"}
            ],
            "Warehouse": [
                dict(_warehouse("All", 1, 10), is_group=1),
                dict(_warehouse("Garage", 2, 5), is_group=1),
                _warehouse("Shelf A", 3, 4),
                _warehouse("Stores", 6, 7),
                dict(_warehouse("On the road", 8, 9), warehouse_type="Transit"),
            ],
            "Bin": [
                {"item_code": "SCR-M3-8", "warehouse": "Shelf A - AC", "actual_qty": 40, "valuation_rate": 0.09},
                {"item_code": "SCR-M3-8", "warehouse": "Stores - AC", "actual_qty": 30, "valuation_rate": 0.11},
                {"item_code": "SCR-M3-8", "warehouse": "On the road - AC", "actual_qty": 99, "valuation_rate": 1},
                {"item_code": "IC-LM358", "warehouse": "Shelf A - AC", "actual_qty": 12, "valuation_rate": 0},
                {"item_code": "SCALE", "warehouse": "Shelf A - AC", "actual_qty": 1, "valuation_rate": 9},
            ],
            "Price List": [{"name": "Standard Buying", "currency": "USD"}],
            "Stock Entry": [],
            "Purchase Order": [],
        }
        self.docs["Bin"][1]["reserved_qty"] = 5
        # What ERPNext makes of its price lists and rules, by item and least quantity.
        self.prices = {
            "SCR-M3-8": [(1, {"price_list_rate": 9.5})],
            "IC-LM358": [(1, {"price_list_rate": 0.45}), (100, {"price_list_rate": 0.45, "discount_percentage": 20})],
        }
        self.refuse = None

    def __call__(self, method, url, query, body):
        assert url.startswith(URL + "/api/"), url
        path = unquote(url[len(URL) + 5 :])
        if self.refuse and path.startswith(self.refuse[0]) and method == "POST":
            said = json.dumps([json.dumps({"message": self.refuse[1], "title": "Message"})])
            return 417, {"exc_type": "ValidationError", "_server_messages": said}
        if path.startswith("method/"):
            return 200, {"message": getattr(self, path.rsplit(".", 1)[-1])(body)}
        _, doctype, *name = path.split("/")
        rows = self.docs[doctype]
        if method == "POST":
            return 200, {"data": self.made(doctype, rows, body)}
        if name:
            row = next(row for row in rows if row["name"] == name[0])
            row.update(body or {})
            return 200, {"data": row}
        return 200, {"data": [row for row in rows if all(self.is_so(row, f) for f in json.loads(query["filters"]))]}

    @staticmethod
    def is_so(row, said):
        if len(said) == 4:  # a filter on a table inside the document
            return any(seller[said[1]] == said[3] for seller in row["supplier_items"])
        field, how, value = said
        return value.strip("%") in str(row.get(field)) if how == "like" else row.get(field) == value

    def made(self, doctype, rows, body):
        names = {"Stock Entry": "MAT-STE-%05d", "Purchase Order": "PUR-ORD-%05d"}
        made = dict(body, name=names[doctype] % (len(rows) + 1))
        if doctype == "Purchase Order":
            made["total"] = round(sum(round(row["rate"] * row["qty"], 2) for row in body["items"]), 2)
        else:
            assert body["docstatus"] == 1
            for row in body["items"]:
                at = (row["item_code"], row["s_warehouse"])
                next(b for b in self.docs["Bin"] if (b["item_code"], b["warehouse"]) == at)["actual_qty"] -= row["qty"]
        rows.append(made)
        return made

    def get_logged_user(self, body):
        return "buyer@example.com"

    def get_party_details(self, body):
        return {"currency": "USD", "buying_price_list": "Standard Buying"}

    def get_item_details(self, body):
        assert body["args"] == body["ctx"]
        said = {}
        for least, price in self.prices.get(body["args"]["item_code"], []):
            if body["args"]["qty"] >= least:
                said = price
        return said


@pytest.fixture
def erpnext(system):
    system.handle = ERPNext()
    return system.handle


def order(ask, parameters, quote):
    dry = ask("order", parameters, cartId=quote["cartId"], dryRun=True)
    return dry, ask("order", parameters, cartId=quote["cartId"], maxTotal=dry["total"], currency=dry["currency"])


@pytest.mark.parametrize(
    "vendor, sku, count, available",
    [
        ("mcmaster", "91290A113", 65, True),  # a supplier's number
        ("mcmaster", "91290A113", 66, False),  # 70 there, 5 of them reserved, and what is on the road is not there
        ("digikey", "296-1014-1-ND", 12, True),  # a supplier with a number for an id
        ("Texas Instruments", "LM358DR", 12, True),  # a manufacturer's number
        ("Analog Devices", "LM358DR", 1, False),  # of that manufacturer
        ("erpnext", "SCR-M3-8", 1, True),  # ERPNext's own item code
        ("erpnext", "91290A113", 1, False),
    ],
)
def test_avail(ask, erpnext, vendor, sku, count, available):
    said = ask("avail", STOCK, vendor=vendor, sku=sku, count=count)
    assert said["available"] is available, said


@pytest.mark.usefixtures("pieces")
@pytest.mark.parametrize(
    "vendor, sku, count, there",
    [
        ("mcmaster", "91290A113", 66, 65),  # 70 there, 5 of them reserved
        ("mcmaster", "91290A113", 65, 65),  # enough
        ("erpnext", "91290A113", 1, 0),  # not ERPNext's code for it
        ("erpnext", "SCALE", 1, 0),  # which one to take is for a person to say
    ],
)
def test_too_few_are_said_how_many_there_are(ask, erpnext, cart, vendor, sku, count, there):
    said = ask("avail", STOCK, vendor=vendor, sku=sku, count=count)
    assert (said["available"], said["pieces"]) == (count <= there, there), said
    if there:
        # And those can be had: the rest is the next supplier's.
        assert ask("quote", STOCK, cart=cart((vendor, sku, there, 1)))["price"] == 0


def test_a_location_is_a_group_of_warehouses_too(ask, erpnext):
    here = dict(STOCK, location="Garage")
    assert ask("avail", here, vendor="erpnext", sku="SCR-M3-8", count=40)["available"]
    assert not ask("avail", here, vendor="erpnext", sku="SCR-M3-8", count=41)["available"]
    with pytest.raises(RuntimeError, match="Acme has no warehouse 'Attic'"):
        ask("avail", dict(STOCK, location="Attic"), vendor="erpnext", sku="SCR-M3-8", count=1)


def test_what_has_a_serial_number_is_not_taken(ask, erpnext):
    said = ask("avail", STOCK, vendor="erpnext", sku="SCALE", count=1)
    assert not said["available"] and "serial numbers" in said["reason"]


def test_which_company(ask, erpnext):
    erpnext.docs["Company"].append({"name": "Umbrella", "default_currency": "EUR"})
    with pytest.raises(RuntimeError, match="set 'company' to the one this is for: 'Acme', 'Umbrella'"):
        ask("avail", STOCK, vendor="erpnext", sku="SCR-M3-8", count=1)
    assert ask("avail", dict(STOCK, company="acme"), vendor="erpnext", sku="SCR-M3-8", count=1)["available"]
    assert not ask("avail", dict(STOCK, company="Umbrella"), vendor="erpnext", sku="SCR-M3-8", count=1)["available"]


def test_stock_is_free_until_its_cost_is_asked_for(ask, erpnext, cart):
    of = cart(("mcmaster", "91290A113", 50, 100))
    assert ask("quote", STOCK, cart=of)["price"] == 0.0
    said = ask("quote", dict(STOCK, useCost=True), cart=of)
    assert said["price"] == pytest.approx(40 * 0.09 + 10 * 0.11) and said["currency"] == "USD"
    # What was received without a price is valued at 0, which is nobody's price.
    said = ask("quote", dict(STOCK, useCost=True), cart=cart(("erpnext", "IC-LM358", 1, 1)))
    assert said["price"] is None and "no cost for IC-LM358" in said["message"]


def test_an_order_issues_the_stock_once(ask, erpnext, cart):
    quote = ask("quote", STOCK, cart=cart(("mcmaster", "91290A113", 50, 100)))
    _, done = order(ask, STOCK, quote)
    assert done["orderId"] == "MAT-STE-00001" and done["url"] == URL + "/app/stock-entry/MAT-STE-00001"
    assert [b["actual_qty"] for b in erpnext.docs["Bin"][:2]] == [0, 20]
    with pytest.raises(RuntimeError, match="ordered already, as MAT-STE-00001"):
        order(ask, STOCK, quote)


def test_purchasing_is_a_draft_per_supplier(ask, erpnext, cart):
    of = cart(("mcmaster", "91290A113", 430, 100), ("Texas Instruments", "LM358DR", 125, 1))
    quote = ask("quote", BUY, cart=of)
    assert quote["price"] == 5 * 9.5 + 125 * 0.36  # packs of a hundred, and what a rule takes off a hundred
    _, done = order(ask, BUY, quote)
    assert (done["orderId"], done["total"]) == ("PUR-ORD-00001, PUR-ORD-00002", 92.5)
    made = {row["supplier"]: row for row in erpnext.docs["Purchase Order"]}
    assert not any(row.get("docstatus") for row in made.values())
    line = made["McMaster-Carr"]["items"][0]
    assert (line["qty"], line["uom"], line["conversion_factor"]) == (5, "Pack", 100)
    line = made["SUP-0002"]["items"][0]
    # The discount is said apart, or ERPNext takes it off again.
    assert (line["price_list_rate"], line["discount_percentage"], line["rate"]) == (0.45, 20, 0.36)
    with pytest.raises(RuntimeError, match="ordered already"):
        order(ask, BUY, quote)


def test_place_orders_submits_them(ask, erpnext, cart):
    places = dict(BUY, placeOrders=True)
    _, done = order(ask, places, ask("quote", places, cart=cart(("erpnext", "SCR-M3-8", 100, 1))))
    assert "placed" in done["message"] and erpnext.docs["Purchase Order"][0]["docstatus"] == 1


def test_no_price_is_not_free(ask, erpnext, cart):
    erpnext.prices = {}
    quote = ask("quote", BUY, cart=cart(("mcmaster", "91290A113", 1, 100)))
    assert quote["price"] is None and "no price for 91290A113 of McMaster-Carr" in quote["message"]


def test_what_erpnext_says_is_passed_on(ask, erpnext, cart):
    quote = ask("quote", BUY, cart=cart(("erpnext", "SCR-M3-8", 100, 1)))
    erpnext.refuse = "resource/Purchase Order", "Row #1: <b>Item</b> is not a purchase item"
    with pytest.raises(RuntimeError, match="Row #1: Item is not a purchase item"):
        order(ask, BUY, quote)


def test_open(opened, erpnext, system):
    for parameters in (STOCK, BUY):
        assert opened(parameters) == {"url": URL + "/app/item"}
    assert system.asked == []  # nobody has to be asked for that
    assert opened(STOCK, vendor="Texas Instruments", sku="LM358DR") == {
        "url": URL + "/app/item/IC-LM358",
        "message": "Texas Instruments LM358DR is IC-LM358 in ERPNext",
    }
    said = opened(STOCK, vendor="mcmaster", sku="nope")
    assert said["url"] == URL + "/app/item" and "nope" in said["message"]


def test_open_wants_an_address_for_the_whole_and_a_key_for_an_item(opened, erpnext):
    assert opened(dict(STOCK, api_key="")) == {"url": URL + "/app/item"}
    assert "pc login" in opened(dict(STOCK, api_key=""), vendor="erpnext", sku="SCR-M3-8")["login"]
    assert "pc login" in opened(dict(STOCK, url=""))["login"]


def test_who_asks(ask, erpnext, system):
    ask("avail", STOCK, vendor="erpnext", sku="SCR-M3-8", count=1)
    assert {headers["Authorization"] for headers in system.headers} == {"token key:secret"}
    system.handle = lambda *asked: (401, {"exc_type": "AuthenticationError"})
    with pytest.raises(RuntimeError, match="did not take the credentials.*'pc login //pub/svc/inventory/erpnext"):
        ask("avail", STOCK, vendor="erpnext", sku="SCR-M3-8", count=1)


def test_login(ask, erpnext, user):
    login = user(url="erp.example.com/app/item/SCR", api_key="key", api_secret="secret")
    said = ask("login", {"role": "stock"}, login=login)["result"]
    assert said["parameters"] == dict(WHO, url=URL) and "buyer@example.com" in said["message"]
    assert login.asked[1] == (URL + "/app/user-profile", ["api_key", "api_secret"])
