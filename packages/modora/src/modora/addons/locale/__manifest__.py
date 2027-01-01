# SPDX-License-Identifier: Apache-2.0
{
    "name": "Locale",
    "version": "0.4.0",
    "summary": "Countries, states, currencies and exchange rates",
    "category": "Hidden",
    "author": "Bytesraw",
    "website": "https://bytesraw.com",
    "license": "Apache-2.0",
    "depends": ["base"],
    "data": [
        "security/groups.py",
        "data/currencies.py",
        "data/countries.py",
        "data/defaults.py",
        "security/sys.access.csv",
        "data/menus.py",
    ],
    "demo": ["demo/companies.py", "demo/rates.py"],
    "post_init": "post_init",
}
