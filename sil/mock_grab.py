"""Mock GrabFood partner platform (uvicorn sil.mock_grab:app)."""
from .mock_platform import GrabVariant, create_app

app = create_app(GrabVariant("grabfood", "GF", "/grabid/v1/oauth2/token",
                             "/integrations/grabfood/orders", "/integrations/grabfood/order-state"))
