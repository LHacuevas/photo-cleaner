"""
Photo Cleaner - Backend API
Main FastAPI application
"""

from contextlib import asynccontextmanager
import re

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from sqlalchemy import text
import uvicorn
import logging

import config
from api import photos, folders, metadata, similar, geo, catalog
from database import init_db, engine
from middleware import (
    global_exception_handler,
    validation_exception_handler,
    CatchAllMiddleware,
    LocalRequestGuard,
    LoggingMiddleware,
)
from utils.image_processing import ImageProcessor

# Logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Bring the database schema up to date before serving requests"""
    logger.info("Arrancando el backend de Photo Cleaner...")
    init_db()
    logger.info("Base de datos preparada")
    yield


# FastAPI App
app = FastAPI(
    title="Photo Cleaner API",
    description="API para gestionar y organizar fotos",
    version="1.0.0",
    lifespan=lifespan
)

# Middleware: the last one added is the outermost
app.add_middleware(CatchAllMiddleware)  # inside CORS, so a 500 still carries CORS headers
app.add_middleware(LoggingMiddleware)

# CORS - Allow the local frontend to connect (any port unless PHOTO_CLEANER_CORS_ORIGINS is set)
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ORIGINS,
    allow_origin_regex=None if config.CORS_ORIGINS else config.LOCALHOST_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _origin_allowed(origin: str) -> bool:
    if config.CORS_ORIGINS:
        return origin in config.CORS_ORIGINS
    return re.fullmatch(config.LOCALHOST_ORIGIN_REGEX, origin) is not None


# Outermost: other websites must not be able to delete/move photos through the browser
app.add_middleware(LocalRequestGuard, origin_allowed=_origin_allowed, allowed_hosts=config.ALLOWED_HOSTS)

# Exception handlers
app.add_exception_handler(Exception, global_exception_handler)
app.add_exception_handler(RequestValidationError, validation_exception_handler)

# Include routers
app.include_router(photos.router, prefix="/api/photos", tags=["photos"])
app.include_router(folders.router, prefix="/api/folders", tags=["folders"])
app.include_router(metadata.router, prefix="/api/metadata", tags=["metadata"])
app.include_router(similar.router, prefix="/api/similar", tags=["similar"])
app.include_router(geo.router, prefix="/api/geo", tags=["geo"])
app.include_router(catalog.router, prefix="/api/catalog", tags=["catalog"])


@app.get("/")
def root():
    """Health check endpoint"""
    return {
        "status": "running",
        "app": "Photo Cleaner API",
        "version": "1.0.0"
    }


@app.get("/api/health")
def health_check():
    """Detailed health check: database reachable and FFmpeg runnable"""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        database_ok = True
    except Exception as e:
        logger.error(f"Ha fallado la comprobación de la base de datos: {e}")
        database_ok = False

    ffmpeg_ok = ImageProcessor.check_ffmpeg()

    return {
        "status": "healthy" if database_ok and ffmpeg_ok else "degraded",
        "database": "connected" if database_ok else "unavailable",
        "ffmpeg": "available" if ffmpeg_ok else "missing"
    }


if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host=config.HOST,
        port=config.PORT,
        reload=True,
        log_level="info"
    )
