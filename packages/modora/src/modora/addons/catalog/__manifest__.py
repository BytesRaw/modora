# SPDX-License-Identifier: Apache-2.0
{
    "name": "Catalogue",
    "version": "0.4.0",
    "summary": "Products, services and bundles with variants, units, barcodes, taxes and price lists",
    "category": "Sales",
    "author": "Bytesraw",
    "website": "https://bytesraw.com",
    "license": "Apache-2.0",
    "application": True,
    "depends": ["contact"],
    "data": [
        "security/groups.py",
        "security/sys.access.csv",
        "data/units.py",
        "data/menus.py",
    ],
    "demo": ["demo/catalog.py"],
}
