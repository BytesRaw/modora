# SPDX-License-Identifier: Apache-2.0
"""Models of the ``sales`` addon."""

from .company import Company, SysSettings
from .contact import ContactOrders
from .order import SalesOrder
from .order_line import SalesOrderLine
from .order_online import SalesOrderOnline
from .order_send import SalesOrderSend, SalesSend
from .performance import SalesPerformance
from .signature import SalesSignature, SysAttachmentSigned
from .target import SalesTarget, SalesTargetMonth
from .template import SalesTemplate, SalesTemplateLine
from .version import SalesOrderVersion

__all__ = [
    "Company", "ContactOrders", "SalesOrder", "SalesOrderLine", "SalesOrderOnline",
    "SalesOrderSend", "SalesOrderVersion", "SalesPerformance", "SalesSend", "SalesSignature",
    "SalesTarget", "SalesTargetMonth", "SalesTemplate", "SalesTemplateLine", "SysAttachmentSigned",
    "SysSettings",
]  # fmt: skip
