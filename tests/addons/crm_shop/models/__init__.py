# SPDX-License-Identifier: Apache-2.0
"""Extensions of the models of the CRM and the shop."""

from .deal import CrmDealOrders, CrmPipelineOrders
from .order import ShopOrderDeal

__all__ = ["CrmDealOrders", "CrmPipelineOrders", "ShopOrderDeal"]
