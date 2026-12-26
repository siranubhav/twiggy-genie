class ShopError(Exception):
    """A refused request. The code is for programs, the message is for people."""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
