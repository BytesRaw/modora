# SPDX-License-Identifier: Apache-2.0
{
    "name": "Locale",
    "version": "0.1.0",
    "summary": "Countries, states, currencies and exchange rates",
    "category": "Hidden",
    "author": "The Modora Authors",
    "license": "Apache-2.0",
    "depends": ["base"],
    "data": [
        "data/currencies.py",
        "data/countries.py",
        "data/defaults.py",
        "security/sys.access.csv",
    ],
    "post_init": "post_init",
}
