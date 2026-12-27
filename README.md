# ERPNext for PartCAD

[ERPNext](https://erpnext.com) as two suppliers of what your [PartCAD](https://partcad.org) designs are made of,
made for `//pub/svc/inventory/erpnext` in the public index:

* **`:stock`** is what is on your shelves already. What is reserved for something else is not
  there. When there are too few for what you need, those are taken and only the rest is bought.
  It is free of charge, or, with `useCost`, at the cost ERPNext has for it;
* **`:purchasing`** is the vendors ERPNext knows, at the prices it has for them. An order is a
  purchase order in ERPNext, left for you to review and send.

Both are one script, `erpnext.py`, over [ERPNext's API](https://docs.frappe.io/framework/user/en/api/rest). They need PartCAD 0.10.149 or
newer.

## Setting it up

Import this package into yours and list both among its suppliers. What is on the shelf is free,
so it is taken from there before anything is bought:

```yaml
dependencies:
  erpnext:
    type: git
    url: https://github.com/partcad/svc-inventory-erpnext

suppliers:
  "erpnext:stock":
  "erpnext:purchasing":
```

Make an API key in ERPNext: open the user, **Settings > API Access > Generate Keys**, and
copy the key and the secret. The user needs the roles **Stock User**, to take from stock, and
**Purchase User**, to order. Then:

```shell
pc login erpnext:stock
```

which asks for ERPNext's address, the key and the secret, checks them, and saves them for both
providers. `ERPNEXT_URL`, `ERPNEXT_API_KEY` and `ERPNEXT_API_SECRET` do as well.

With several companies in ERPNext, set `company` to the one this is for.

## Using it

```shell
pc supply find :my-robot#1
pc supply quote :my-robot#1
pc supply order --provider erpnext:stock <the cart id it printed>
```

A part is looked up by the `vendor` and `sku` it declares:

| the part's `vendor` | its `sku` is |
| --- | --- |
| a supplier in ERPNext | the supplier part number in the item's Supplier Items |
| a manufacturer in ERPNext | the manufacturer part number in an Item Manufacturer |
| `erpnext` | the item code |

| `pc supply order` of | does in ERPNext |
| --- | --- |
| `:stock` | submits a **Stock Entry** (Material Issue), with a `PartCAD-...` marker in its remarks |
| `:purchasing` | makes a **draft Purchase Order** per supplier, or a submitted one with `placeOrders` |

`pc supply order` says what it is about to do and what it comes to, and asks first. A quote is
ordered once: what it made is looked for by its marker, and a second order of the same quote is
refused.

```shell
pc supply open -p erpnext:stock :my-robot
```

opens the item in ERPNext, in the browser `pc login` uses. **Find in...** on a part in PartCAD's
editor extension does the same. Without a part, or with one ERPNext does not have, its list of
items opens. This needs a PartCAD that has `pc supply open`.

## Settings

Enrich a provider in your package, and list that one among its suppliers:

```yaml
providers:
  shelves:
    type: enrich
    source: "erpnext:stock"
    with:
      useCost: true
      location: Garage
```

or set them for yourself in `~/.partcad/config.yaml`, under `parameters:` and the full name of
the provider, the one `pc login` said.

| | | |
| --- | --- | --- |
| `:stock` | `useCost` | Count what is taken at the cost ERPNext has for it, and not as free (0.00). What has no cost there has no price then |
| `:stock` | `location` | Take from this place alone, and what is inside it |
| `:stock` | `currency` | What to say 0.00 in. Yours unless said |
| `:purchasing` | `placeOrders` | Place the purchase orders, rather than leaving them as drafts |
| both | `company` | The company this is for, where there are several |

## Good to know

* Stock counts less what is reserved, in every warehouse of the company but the transit ones.
  Set `location` if work in progress is kept in a warehouse of its own and is not to be taken.
* `useCost` counts the valuation rate of the warehouse it is taken from. A rate of 0 is what
  stock received without a price has, and is not taken for one.
* A price is the one ERPNext's own purchase order form comes up with: the supplier's price
  list, the Item Prices in it and the Pricing Rules over them.
* ERPNext rounds a rate to the site's Currency Precision, two digits unless an administrator
  says more. Parts priced below a cent need it to say more.
* When there are fewer than you need, `pc supply` takes those from here and asks your next
  supplier for the rest: with four of ten screws free, six are bought. That takes PartCAD
  0.10.155 or newer; an older one takes all of a part from one supplier.
* An order is of all that was quoted: when some of it is no longer there, nothing is taken.
* A quote is before tax and shipping, and in one currency.

## What it was checked against

Run by hand against ERPNext 15, for everything in this README but `pc supply open`, with pricing
rules that set a rate, a discount and a margin. Not run against ERPNext 16, which renames an
argument of the method that prices are asked of; both names are sent.

## Tests

```shell
pip install partcad pytest
pytest
```
