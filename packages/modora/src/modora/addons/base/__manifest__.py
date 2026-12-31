# SPDX-License-Identifier: Apache-2.0
{
    "name": "Base",
    "version": "0.4.0",
    "summary": "Framework models: modules, models, users, groups, companies, access rules, "
    "languages, sequences, parameters and attachments",
    "category": "Hidden",
    "author": "Bytesraw",
    "website": "https://bytesraw.com",
    "license": "Apache-2.0",
    "depends": [],
    "data": [
        "security/groups.py",
        "data/sys.lang.csv",
        "data/base_records.py",
        "data/schedules.py",
        "data/sys_config.py",
        "data/crons.py",
        "security/sys.access.csv",
        "data/menus.py",
    ],
    "demo": ["demo/users.py", "demo/companies.py"],
}
