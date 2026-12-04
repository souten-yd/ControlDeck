"""分散の掲示板（Noesis が正本）の ControlDeck 側。送り箱（outbox.py）・書く前の関所（guard.py）・MCP の道具 post/read/ask/claim（tools.py）。
設計の正は docs/PLAN-board-and-skills.md（3.1・6.3・7・9・11.1）。通信は news/hub_link.call の 1 本（新しい道は作らない）。"""
