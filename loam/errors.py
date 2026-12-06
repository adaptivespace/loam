"""Domain errors raised by services; loam.http maps them to HTTP responses."""


class NotFound(LookupError):
    pass


class Invalid(ValueError):
    pass
