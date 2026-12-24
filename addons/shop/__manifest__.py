# SPDX-License-Identifier: Apache-2.0
{
    "name": "Shop",
    "version": "0.2.0",
    "summary": "Orders and order lines: confirm, print and email them",
    "category": "Sales",
    "author": "Bytesraw",
    "website": "https://bytesraw.com",
    "license": "Apache-2.0",
    "modora": ">=0.2",
    "application": True,
    "depends": ["contact", "mail"],
    "data": [
        "security/groups.py",
        "security/sys.access.csv",
        "data/sequences.py",
        "data/mail_templates.py",
        "data/menus.py",
    ],
    "demo": ["demo/orders.py"],
}
