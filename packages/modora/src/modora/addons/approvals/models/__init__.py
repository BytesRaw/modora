# SPDX-License-Identifier: Apache-2.0
"""Models of the ``approvals`` addon."""

from .inbox import MailDeviceApproval, MailInboxApproval
from .mixin import ApprovalMixin
from .request import ApprovalRefuse, ApprovalRequest, ApprovalStep
from .rule import ApprovalRule
from .substitute import ApprovalSubstitute

__all__ = [
    "ApprovalMixin", "ApprovalRefuse", "ApprovalRequest", "ApprovalRule", "ApprovalStep",
    "ApprovalSubstitute", "MailDeviceApproval", "MailInboxApproval",
]  # fmt: skip
