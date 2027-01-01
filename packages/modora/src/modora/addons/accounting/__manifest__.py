# SPDX-License-Identifier: Apache-2.0
{
    "name": "Accounting",
    "version": "0.5.0",
    "summary": "The ledger: accounts, journals and entries that cannot be changed once they are "
    "posted, with numbers without gaps",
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
    "demo": ["demo/users.py", "demo/ledger.py"],
}
