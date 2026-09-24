from api.routers.books       import router as books_router
from api.routers.designs     import router as designs_router
from api.routers.jobs        import router as jobs_router
from api.routers.logs        import router as logs_router
from api.routers.skills      import router as skills_router
from api.routers.gpu_monitor import router as gpu_monitor_router
from api.routers.v2          import router as v2_router

__all__ = [
    "books_router", "designs_router", "jobs_router",
    "logs_router", "skills_router", "gpu_monitor_router",
    "v2_router",
]
