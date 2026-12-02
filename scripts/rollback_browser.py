"""Serve one rollback-owned SQL connection for local browser acceptance only."""
import asyncio
from pathlib import Path
import re
import threading
from time import sleep
import uvicorn


def serve(app, name, port=8016):
    assert re.fullmatch('[a-z-]+', name) and port==8016
    class SerializedFixture:
        def __init__(self, app): self.app=app; self.mutex=asyncio.Lock()
        async def __call__(self, scope, receive, send):
            if scope['type']=='http':
                async with self.mutex: await self.app(scope, receive, send)
            else: await self.app(scope, receive, send)
    app.add_middleware(SerializedFixture)
    stop_file=Path(__file__).resolve().parents[1]/'.local'/(name+'-browser.stop')
    stop_file.unlink(missing_ok=True)
    server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=port,log_level='warning'))
    def wait_for_stop():
        while not stop_file.exists() and not server.should_exit: sleep(.25)
        server.should_exit=True
    threading.Thread(target=wait_for_stop,daemon=True).start()
    print(f'ROLLBACK browser server ready at 127.0.0.1:{port}',flush=True)
    server.run()
