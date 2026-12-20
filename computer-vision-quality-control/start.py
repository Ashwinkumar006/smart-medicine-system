# MIT License — Copyright (c) 2026 SaiVenkataGaneshBandaluppi
"""Entry point — run with: python start.py"""

import uvicorn

if __name__ == "__main__":
    uvicorn.run("app.main:app", host="0.0.0.0", port=8007, reload=False)
