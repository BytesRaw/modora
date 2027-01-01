# SPDX-License-Identifier: Apache-2.0
{
    "name": "Sales",
    "version": "0.4.0",
    "summary": "Quotations that customers read and sign online, the orders they become, "
    "and what was sold to whom, by whom and with what margin",
    "category": "Sales",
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
    "demo": ["demo/users.py", "demo/companies.py", "demo/orders.py"],
}
