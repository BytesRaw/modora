# SPDX-License-Identifier: Apache-2.0
{
    "name": "AI",
    "version": "0.1.0",
    "summary": "Ora, the assistant that acts with the user's rights: model providers, chats, "
    "usage and budgets",
    "category": "Productivity",
    "author": "Bytesraw",
    "website": "https://bytesraw.com",
    "license": "Apache-2.0",
    "depends": ["mail"],
    "data": [
        "security/groups.py",
        "security/sys.access.csv",
        "data/llms.py",
        "data/ora.py",
        "data/crons.py",
        "data/menus.py",
    ],
}
