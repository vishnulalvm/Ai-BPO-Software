"""The agent runtime: how a step of a task is done by an AI model.

- ``registry``: which model does which kind of work, and what it costs.
- ``chat``: one way to talk to any provider's model. ``providers`` holds the three adapters.
- ``router``: finds the key, calls the model, tries again or falls back, and writes every call down.
- ``tools``: what a model may look up while it works.
- ``guard``: keeps content apart from instructions in a prompt.
- ``agent``: the steps themselves: do an action, write a message, decide a condition.

Only the worker uses this package. The API never calls a model.
"""
