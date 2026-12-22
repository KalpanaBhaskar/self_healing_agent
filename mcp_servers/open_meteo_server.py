import httpx
from fastmcp import FastMCP

mcp = FastMCP("read-only weather")


@mcp.tool
async def get_current_weather(latitude: float, longitude: float) -> dict:
    """Fetch read-only current weather for an incident location."""
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ValueError("Invalid coordinates")
    url = "https://api.open-meteo.com/v1/forecast"
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.get(
            url,
            params={"latitude": latitude, "longitude": longitude, "current": "temperature_2m,weather_code"},
        )
        response.raise_for_status()
        return response.json()


if __name__ == "__main__":
    mcp.run()
