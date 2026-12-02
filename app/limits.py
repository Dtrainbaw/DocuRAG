from starlette.responses import JSONResponse


class UploadLimit:
    """Bound multipart envelope bytes before the parser spools an upload."""
    def __init__(self, app, maximum):
        self.app, self.maximum = app, maximum

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or (scope["method"],scope["path"]) != ("POST","/documents"):
            return await self.app(scope,receive,send)
        data = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            data.extend(message.get("body",b""))
            if len(data) > self.maximum:
                return await JSONResponse({"detail":"upload too large"},413)(scope,receive,send)
            if not message.get("more_body"):
                break

        async def replay():
            nonlocal data
            if data is None:
                return await receive()
            body, data = bytes(data), None
            return {"type":"http.request","body":body,"more_body":False}

        await self.app(scope,replay,send)

