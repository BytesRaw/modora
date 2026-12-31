# SPDX-License-Identifier: Apache-2.0
"""Extensions of the models of the CRM and of sales."""

from .deal import CrmDealOrders, CrmPipelineOrders
from .order import SalesOrderDeal

__all__ = ["CrmDealOrders", "CrmPipelineOrders", "SalesOrderDeal"]
