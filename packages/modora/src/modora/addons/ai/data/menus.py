# SPDX-License-Identifier: Apache-2.0
"""The AI app: chats with Ora for its users; providers, models, budgets and usage for
managers."""

from modora.data import action, menu

USER = ["ai.group_user"]
MANAGER = ["ai.group_manager"]

RECORDS = [
    action("action_chats", "Chats with Ora", "ai.chat", path="ora"),
    action("action_providers", "AI providers", "ai.provider", path="ai-providers"),
    action("action_llms", "AI models", "ai.llm", path="ai-models"),
    action("action_budgets", "AI budgets", "ai.budget", path="ai-budgets"),
    action("action_runs", "AI usage", "ai.run", path="ai-usage"),
    menu("menu_ai", "AI", sequence=800, groups=USER, icon="ai/icons/ai.svg"),
    menu("menu_chats", "Chats", parent="menu_ai", action="action_chats", sequence=10),
    menu("menu_runs", "Usage", parent="menu_ai", action="action_runs", sequence=20),
    menu("menu_config", "Configuration", parent="menu_ai", sequence=90, groups=MANAGER),
    menu("menu_providers", "Providers", parent="menu_config", action="action_providers",
         sequence=10),
    menu("menu_llms", "Models", parent="menu_config", action="action_llms", sequence=20),
    menu("menu_budgets", "Budgets", parent="menu_config", action="action_budgets",
         sequence=30),
]  # fmt: skip
