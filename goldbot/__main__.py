import os

import uvicorn

if __name__ == "__main__":
    host = os.getenv("GOLDBOT_HOST", "127.0.0.1")
    port = int(os.getenv("GOLDBOT_PORT", "8000"))
    print(f"\n  GoldBot beží na http://{host}:{port}  (iba DEMO / paper trading)\n")
    uvicorn.run("goldbot.server:app", host=host, port=port, reload=False)
