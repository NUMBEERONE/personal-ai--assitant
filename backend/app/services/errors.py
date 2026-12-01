class ValidationError(ValueError):
    """Bad user/LLM input. The message is safe to show to the user."""


class NotFound(LookupError):
    pass
