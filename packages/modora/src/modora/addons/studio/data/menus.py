# SPDX-License-Identifier: Apache-2.0
from modora.data import Record, action, menu

ADMIN = ["base.group_admin"]

RECORDS = [
    action("action_customizations", "Customized screens", "studio.customization",
           path="customized-screens"),
    menu("menu_customizations", "Customized screens", parent="base.menu_technical",
         action="action_customizations", sequence=25, groups=ADMIN),
    Record("action_menus", "sys.action", {"name": "Arrange menus", "type": "client", "tag": "studio.menus",
                                          "path": "arrange-menus"}),
    menu("menu_menus", "Arrange menus", parent="base.menu_technical", action="action_menus", sequence=26,
         groups=["group_studio"]),
    action("action_export", "Export customizations", "studio.export", views=["form"],
           path="export-customizations"),
    menu("menu_export", "Export customizations", parent="base.menu_technical",
         action="action_export", sequence=27, groups=ADMIN),
]  # fmt: skip
