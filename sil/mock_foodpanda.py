"""Mock foodpanda / Delivery Hero partner platform (uvicorn sil.mock_foodpanda:app)."""
from .mock_platform import PandaVariant, create_app

app = create_app(PandaVariant("foodpanda", "FP", "/v2/oauth/token",
                              "/integrations/foodpanda/orders", "/integrations/foodpanda/status"))
