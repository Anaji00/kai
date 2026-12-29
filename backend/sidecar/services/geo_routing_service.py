import math
import logging
import httpx
from typing import Dict, Any, List, Optional
from sqlalchemy.orm import Session
from backend.config import settings
from backend.sidecar.models import SanctuaryRoute, SomaticPointOfInterest, generate_uuid_str

logger = logging.getLogger("kai_geo_routing_service")


def calculate_haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """
    Calculate geodesic surface distance in kilometers using the Haversine formula.
    """
    R = 6371.0  # Earth radius in kilometers
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2 +
         math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) *
         math.sin(dlon / 2) ** 2)
    a = min(1.0, max(0.0, a))
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return round(R * c, 2)


def estimate_transit_time_and_vehicle(distance_km: float, terrain: str = "COASTAL") -> Dict[str, Any]:
    """
    Drive time for the terrain, and the kind of vehicle that suits the distance.
    """
    terrain_speeds = {
        "COASTAL": 55.0,   # Winding coastal roads
        "MOUNTAIN": 38.0,  # Cliffside curves & switchbacks
        "JUNGLE": 26.0,    # Unpaved rainforest canopy tracks
    }
    speed = terrain_speeds.get(terrain.upper(), 50.0)
    hours = distance_km / speed
    minutes = max(15, int(round(hours * 60)))

    if distance_km > 180:
        vehicle = "Car, or a short flight"
        road_cond = "Long drive"
        scenic_desc = f"About {minutes} minutes by car. Consider a connecting flight."
    elif distance_km > 75:
        vehicle = "SUV"
        road_cond = "Highway and local roads"
        scenic_desc = f"About {minutes} minutes by car. Plan one stop."
    else:
        vehicle = "Van or SUV"
        road_cond = "Paved road"
        scenic_desc = f"About {minutes} minutes by car."

    return {
        "distance_km": distance_km,
        "estimated_minutes": minutes,
        "recommended_vehicle": vehicle,
        "road_conditions": road_cond,
        "scenic_description": scenic_desc
    }


def fetch_dynamic_road_route(
    origin_lat: float,
    origin_lon: float,
    dest_lat: float,
    dest_lon: float,
    terrain: str = "COASTAL"
) -> Dict[str, Any]:
    """
    Queries official dynamic mapping APIs (OSRM, OpenRouteService, Mapbox, or Google)
    to calculate real turn-by-turn road distance, actual travel duration, and polyline coordinates.
    Falls back gracefully to geodesic calculation on network error.
    """
    provider = getattr(settings, "MAP_PROVIDER", "osrm").lower()
    geometry: List[List[float]] = []
    real_distance_km: Optional[float] = None
    real_minutes: Optional[int] = None

    # 1. Mapbox Directions API (if configured)
    if provider == "mapbox" and getattr(settings, "MAPBOX_ACCESS_TOKEN", ""):
        try:
            token = settings.MAPBOX_ACCESS_TOKEN
            url = (
                f"https://api.mapbox.com/directions/v5/mapbox/driving/"
                f"{origin_lon},{origin_lat};{dest_lon},{dest_lat}"
                f"?geometries=geojson&overview=full&access_token={token}"
            )
            with httpx.Client(timeout=4.0) as client:
                res = client.get(url)
                if res.status_code == 200:
                    data = res.json()
                    route = data["routes"][0]
                    real_distance_km = round(route["distance"] / 1000.0, 1)
                    real_minutes = max(15, int(round(route["duration"] / 60.0)))
                    # Mapbox returns [lon, lat] -> convert to [lat, lon] for Leaflet
                    geometry = [[pt[1], pt[0]] for pt in route["geometry"]["coordinates"]]
                    logger.info(f"Fetched Mapbox route: {real_distance_km} km, {real_minutes} min")
        except Exception as e:
            logger.warning(f"Mapbox API failed, falling back: {e}")

    # 2. OpenRouteService API (if configured)
    elif provider == "openrouteservice" and getattr(settings, "OPENROUTESERVICE_API_KEY", ""):
        try:
            headers = {"Authorization": settings.OPENROUTESERVICE_API_KEY}
            url = (
                f"https://api.openrouteservice.org/v2/directions/driving-car"
                f"?start={origin_lon},{origin_lat}&end={dest_lon},{dest_lat}"
            )
            with httpx.Client(timeout=4.0) as client:
                res = client.get(url, headers=headers)
                if res.status_code == 200:
                    data = res.json()
                    feat = data["features"][0]
                    summary = feat["properties"]["summary"]
                    real_distance_km = round(summary["distance"] / 1000.0, 1)
                    real_minutes = max(15, int(round(summary["duration"] / 60.0)))
                    geometry = [[pt[1], pt[0]] for pt in feat["geometry"]["coordinates"]]
                    logger.info(f"Fetched ORS route: {real_distance_km} km, {real_minutes} min")
        except Exception as e:
            logger.warning(f"OpenRouteService API failed, falling back: {e}")

    # 3. Default: Official Public OSRM (Open Source Routing Machine)
    if real_distance_km is None:
        try:
            # OSRM public server: http://router.project-osrm.org/route/v1/driving/{lon1},{lat1};{lon2},{lat2}
            url = (
                f"https://router.project-osrm.org/route/v1/driving/"
                f"{origin_lon},{origin_lat};{dest_lon},{dest_lat}"
                f"?overview=full&geometries=geojson"
            )
            with httpx.Client(timeout=4.5) as client:
                res = client.get(url)
                if res.status_code == 200:
                    data = res.json()
                    if data.get("code") == "Ok" and data.get("routes"):
                        route = data["routes"][0]
                        real_distance_km = round(route["distance"] / 1000.0, 1)
                        real_minutes = max(15, int(round(route["duration"] / 60.0)))
                        geometry = [[round(pt[1], 5), round(pt[0], 5)] for pt in route["geometry"]["coordinates"]]
                        logger.info(f"Fetched OSRM road route: {real_distance_km} km, {real_minutes} min, {len(geometry)} points")
        except Exception as e:
            logger.warning(f"OSRM routing failed or timed out: {e}")

    # Fallback to geodesic Haversine calculation if offline or API unavailable
    if real_distance_km is None:
        dist_km = calculate_haversine_distance(origin_lat, origin_lon, dest_lat, dest_lon)
        transit = estimate_transit_time_and_vehicle(dist_km, terrain)
        real_distance_km = transit["distance_km"]
        real_minutes = transit["estimated_minutes"]
        # Approximate 5-step interpolated line
        geometry = [
            [round(origin_lat + (dest_lat - origin_lat) * (i / 4.0), 5),
             round(origin_lon + (dest_lon - origin_lon) * (i / 4.0), 5)]
            for i in range(5)
        ]
        recommended_vehicle = transit["recommended_vehicle"]
        road_conditions = transit["road_conditions"]
        scenic_description = transit["scenic_description"]
    else:
        transit = estimate_transit_time_and_vehicle(real_distance_km, terrain)
        recommended_vehicle = transit["recommended_vehicle"]
        road_conditions = transit["road_conditions"]
        scenic_description = (
            f"Official road route ({real_distance_km} km &middot; ~{real_minutes} peaceful minutes). "
            f"{transit['scenic_description']}"
        )

    return {
        "distance_km": real_distance_km,
        "estimated_minutes": real_minutes,
        "route_geometry": geometry,
        "recommended_vehicle": recommended_vehicle,
        "road_conditions": road_conditions,
        "scenic_description": scenic_description
    }


def compute_custom_route(
    origin_name: str,
    origin_lat: float,
    origin_lon: float,
    dest_name: str,
    dest_lat: float,
    dest_lon: float,
    sanctuary_slug: str = "cozumel-2027",
    terrain: str = "COASTAL"
) -> Dict[str, Any]:
    """
    Computes dynamic road route between two points and returns client-friendly scenic travel details.
    """
    route_details = fetch_dynamic_road_route(
        origin_lat=origin_lat,
        origin_lon=origin_lon,
        dest_lat=dest_lat,
        dest_lon=dest_lon,
        terrain=terrain
    )
    return {
        "sanctuary_slug": sanctuary_slug,
        "origin_name": origin_name,
        "origin_lat": origin_lat,
        "origin_lon": origin_lon,
        "destination_name": dest_name,
        "destination_lat": dest_lat,
        "destination_lon": dest_lon,
        "distance_km": route_details["distance_km"],
        "estimated_minutes": route_details["estimated_minutes"],
        "route_geometry": route_details["route_geometry"],
        "scenic_description": route_details["scenic_description"],
        "recommended_vehicle": route_details["recommended_vehicle"],
        "road_conditions": route_details["road_conditions"]
    }


def seed_default_routes_and_pois_if_empty(db: Session) -> None:
    """
    Seeds baseline sanctuary routes and somatic nature points of interest across all retreats.
    Ensures Puerto Vallarta (2027 flagship) is always seeded even if other retreats exist.
    """
    existing_slugs = set(r.sanctuary_slug for r in db.query(SanctuaryRoute).all())
    
    routes_to_add = []
    if "puerto-vallarta" not in existing_slugs and "puerto-vallarta-2027" not in existing_slugs:
        routes_to_add.append(
            SanctuaryRoute(
                id=generate_uuid_str(),
                sanctuary_slug="puerto-vallarta",
                origin_name="Licenciado Gustavo Díaz Ordaz International Airport (PVR)",
                origin_lat=20.6801,
                origin_lon=-105.2542,
                destination_name="Marival Armony, Banderas Bay",
                destination_lat=20.7356,
                destination_lon=-105.3887,
                distance_km=28.4,
                estimated_minutes=35,
                scenic_description="About 35 minutes along the coast of Banderas Bay.",
                recommended_vehicle="Van or SUV",
                road_conditions="Paved highway",
                route_geometry=[
                    [20.6801, -105.2542],
                    [20.7010, -105.2950],
                    [20.7250, -105.3400],
                    [20.7356, -105.3887]
                ]
            )
        )
    if "nosara" not in existing_slugs:
        routes_to_add.append(
            SanctuaryRoute(
                id=generate_uuid_str(),
                sanctuary_slug="nosara",
                origin_name="Liberia International Airport (LIR)",
                origin_lat=10.5933,
                origin_lon=-85.5444,
                destination_name="Nosara",
                destination_lat=9.9806,
                destination_lon=-85.6667,
                distance_km=114.8,
                estimated_minutes=135,
                scenic_description="A little over 2 hours. The last part is unpaved.",
                recommended_vehicle="4WD SUV",
                road_conditions="Paved highway, then a dirt road",
                route_geometry=[
                    [10.5933, -85.5444],
                    [10.4500, -85.5200],
                    [10.3100, -85.5800],
                    [10.1500, -85.6200],
                    [9.9806, -85.6667]
                ]
            )
        )
    if "amalfi" not in existing_slugs:
        routes_to_add.append(
            SanctuaryRoute(
                id=generate_uuid_str(),
                sanctuary_slug="amalfi",
                origin_name="Naples Capodichino Airport (NAP)",
                origin_lat=40.8860,
                origin_lon=14.2908,
                destination_name="Amalfi Coast",
                destination_lat=40.6340,
                destination_lon=14.6027,
                distance_km=62.4,
                estimated_minutes=75,
                scenic_description="About 75 minutes on the coast road, longer in summer traffic.",
                recommended_vehicle="Van or car",
                road_conditions="Paved, narrow and winding",
                route_geometry=[
                    [40.8860, 14.2908],
                    [40.8200, 14.3800],
                    [40.7300, 14.4900],
                    [40.6340, 14.6027]
                ]
            )
        )
    if "bali" not in existing_slugs:
        routes_to_add.append(
            SanctuaryRoute(
                id=generate_uuid_str(),
                sanctuary_slug="bali",
                origin_name="Ngurah Rai International Airport (DPS)",
                origin_lat=-8.7482,
                origin_lon=115.1672,
                destination_name="Ubud",
                destination_lat=-8.5069,
                destination_lon=115.2625,
                distance_km=42.1,
                estimated_minutes=70,
                scenic_description="About 70 minutes from the airport to Ubud.",
                recommended_vehicle="Van or SUV",
                road_conditions="Paved road",
                route_geometry=[
                    [-8.7482, 115.1672],
                    [-8.6800, 115.2100],
                    [-8.5800, 115.2400],
                    [-8.5069, 115.2625]
                ]
            )
        )
    if "riviera-maya" not in existing_slugs and "riviera_maya" not in existing_slugs:
        routes_to_add.append(
            SanctuaryRoute(
                id=generate_uuid_str(),
                sanctuary_slug="riviera-maya",
                origin_name="Cancún International Airport (CUN)",
                origin_lat=21.0365,
                origin_lon=-86.8770,
                destination_name="Riviera Maya",
                destination_lat=20.2114,
                destination_lon=-87.4654,
                distance_km=118.0,
                estimated_minutes=85,
                scenic_description="About 85 minutes on the highway south from Cancún.",
                recommended_vehicle="SUV or van",
                road_conditions="Paved highway",
                route_geometry=[
                    [21.0365, -86.8770],
                    [20.7500, -87.0500],
                    [20.4500, -87.2500],
                    [20.2114, -87.4654]
                ]
            )
        )
    if routes_to_add:
        db.add_all(routes_to_add)
        db.commit()

    # Seed POIs ensuring Puerto Vallarta is represented
    existing_poi_slugs = set(p.sanctuary_slug for p in db.query(SomaticPointOfInterest).all())
    pois_to_add = []
    if "puerto-vallarta" not in existing_poi_slugs and "puerto-vallarta-2027" not in existing_poi_slugs:
        pois_to_add.extend([
            SomaticPointOfInterest(
                id=generate_uuid_str(),
                sanctuary_slug="puerto-vallarta",
                name="Melange Spa at Marival Armony",
                category="HOT_SPRINGS",
                lat=20.7356,
                lon=-105.3887,
                description="Spa with warm and cool pools and a steam room.",
                vagus_nerve_benefit="A good first stop after a long flight.",
                ideal_visiting_time="Afternoon (2:00 PM – 4:30 PM)"
            ),
            SomaticPointOfInterest(
                id=generate_uuid_str(),
                sanctuary_slug="puerto-vallarta",
                name="Banderas Bay whale lookout",
                category="SUNSET_BLUFF",
                lat=20.7310,
                lon=-105.3920,
                description="Lookout over the bay. Humpback whales pass in winter.",
                vagus_nerve_benefit="A good place to watch the sunset.",
                ideal_visiting_time="5:15 PM – 6:15 PM"
            ),
            SomaticPointOfInterest(
                id=generate_uuid_str(),
                sanctuary_slug="puerto-vallarta",
                name="Wixárika (Huichol) cacao circle",
                category="SACRED_WATER",
                lat=20.7380,
                lon=-105.3850,
                description="Local storytelling and cacao tasting.",
                vagus_nerve_benefit="A cultural activity for the whole group.",
                ideal_visiting_time="7:00 AM – 8:30 AM"
            )
        ])
    if "nosara" not in existing_poi_slugs:
        pois_to_add.extend([
            SomaticPointOfInterest(
                id=generate_uuid_str(),
                sanctuary_slug="nosara",
                name="Mala Noche waterfall",
                category="WATERFALL",
                lat=9.9880,
                lon=-85.6420,
                description="Freshwater pool and waterfall in the forest.",
                vagus_nerve_benefit="A short walk and a swim.",
                ideal_visiting_time="Early morning"
            ),
            SomaticPointOfInterest(
                id=generate_uuid_str(),
                sanctuary_slug="nosara",
                name="Playa Pelada sunset lookout",
                category="SUNSET_BLUFF",
                lat=9.9833,
                lon=-85.6720,
                description="Open view over the Pacific.",
                vagus_nerve_benefit="A good place to end the day.",
                ideal_visiting_time="5:15 PM – 6:00 PM"
            )
        ])
    if pois_to_add:
        db.add_all(pois_to_add)
        db.commit()
