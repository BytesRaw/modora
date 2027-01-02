# SPDX-License-Identifier: Apache-2.0
{
    "name": "Accounting",
    "version": "0.5.1",
    "summary": "The ledger: accounts, journals and entries that cannot be changed once they are "
    "posted, with numbers without gaps, other currencies and projects",
    "category": "Accounting",
    "author": "Bytesraw",
    "website": "https://bytesraw.com",
    "license": "Apache-2.0",
    "application": True,
    "depends": ["contact", "catalog", "mail"],
    "data": [
        "security/groups.py",
        "security/sys.access.csv",
        "data/menus.py",
        "data/crons.py",
    ],
    "demo": [
        "demo/users.py",
        "demo/accounts.py",
        "demo/company.py",
        "demo/ledger.py",
        "demo/settled.py",
    ],
}
