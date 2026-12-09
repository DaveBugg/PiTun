from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from .registration import router

app = FastAPI(title="PiTun's Group Controller")
app.include_router(router)


@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc):
    return JSONResponse(status_code=422, content={"detail": "Invalid request"})


@app.get("/fleet/health")
async def health() -> dict[str, str]:
    return {"service": "pitun-group", "status": "ok"}
