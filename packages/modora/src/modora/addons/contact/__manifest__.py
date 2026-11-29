# SPDX-License-Identifier: Apache-2.0
{
    "name": "Contacts",
    "version": "0.1.0",
    "summary": "Companies and people: addresses, phones, emails and tags",
    "category": "Contacts",
    "author": "Bytesraw",
    "website": "https://bytesraw.com",
    "license": "Apache-2.0",
    "application": True,
    "depends": ["base", "locale"],
    "data": [
        "security/sys.access.csv",
        "data/menus.py",
    ],
    "demo": ["demo/contacts.py"],
}
