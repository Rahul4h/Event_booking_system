class ApplicationError(Exception):
    """Transport-neutral failure raised by an application use case."""
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
