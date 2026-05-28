from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    app_name: str = "多仓库库存调度系统"
    debug: bool = True

    database_url: str = "sqlite:///./inventory.db"

    logistics_sf_api_key: str = ""
    logistics_sf_api_url: str = "https://api.sf-express.com/openapi"
    logistics_jd_api_key: str = ""
    logistics_jd_api_url: str = "https://api.jdl.com/openapi"

    allocation_max_distance_km: float = 50.0
    allocation_min_fulfill_rate: float = 0.8
    allocation_cost_weight: float = 0.6
    allocation_distance_weight: float = 0.4

    class Config:
        env_file = ".env"


settings = Settings()