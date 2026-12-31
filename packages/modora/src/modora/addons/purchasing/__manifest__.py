# SPDX-License-Identifier: Apache-2.0
{
    "name": "Purchasing",
    "version": "0.4.0",
    "summary": "Ask several suppliers, compare their answers side by side, order, and follow what "
    "is still to come, what is late and what was spent",
    "category": "Purchasing",
    "author": "Bytesraw",
    "website": "https://bytesraw.com",
    "license": "Apache-2.0",
    "application": True,
    "depends": ["catalog", "mail", "approvals"],
    "data": [
        "security/groups.py",
        "security/sys.access.csv",
        "data/sequence.py",
        "data/menus.py",
    ],
    "demo": ["demo/users.py", "demo/purchases.py"],
}
