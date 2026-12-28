# SPDX-License-Identifier: Apache-2.0
"""The discount (in percent) above which a shop manager must confirm the order."""

from modora.data import call

NOUPDATE = True

RECORDS = [call("sys.config", "set_param", "shop_discount.manager_limit", "20")]
