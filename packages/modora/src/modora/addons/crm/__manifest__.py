# SPDX-License-Identifier: Apache-2.0
{
    "name": "CRM",
    "version": "0.2.0",
    "summary": "Deals from first contact to close, in pipelines of your own: what they are worth, "
    "what comes next, who works on them and how they are won",
    "category": "Sales",
    "author": "Bytesraw",
    "website": "https://bytesraw.com",
    "license": "Apache-2.0",
    "depends": ["contact", "mail", "agenda", "attribution"],
    "data": [
        "security/groups.py",
        "security/sys.access.csv",
        "data/menus.py",
        "data/pipelines.py",
        "data/crons.py",
    ],
    "demo": ["demo/users.py", "demo/deals.py"],
    "uninstall": "uninstall",
}
