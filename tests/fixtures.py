"""Hand-crafted JSON fixtures mirroring real /finder/search responses.

Field shapes verified against:
- POST https://api.leboncoin.fr/finder/search payloads observed in
  several open-source scrapers (Khaliq12345/leboncoinScraper,
  ynizon/leboncoin, etc.).
- Field paths used by the leboncoin web app's __NEXT_DATA__.

These are illustrative — values are synthetic, structure is real.
"""

AD_FULL = {
    "list_id": 2812345678,
    "first_publication_date": "2026-05-28 14:23:11",
    "index_date": "2026-05-28 14:23:11",
    "status": "active",
    "category_id": "2",
    "category_name": "Voitures",
    "subject": "Renault Clio IV 1.5 dCi 90ch",
    "body": "Vends Clio IV en très bon état, entretien suivi, non fumeur.",
    "ad_type": "offer",
    "url": "https://www.leboncoin.fr/voitures/2812345678.htm",
    "price": [7900],
    "price_cents": [790000],
    "images": {
        "nb_images": 3,
        "thumb_url": "https://img.leboncoin.fr/api/v1/lbcpb1/images/aa/bb/cc.jpg?rule=ad-thumb",
        "small_url": "https://img.leboncoin.fr/api/v1/lbcpb1/images/aa/bb/cc.jpg?rule=ad-small",
        "urls": [
            "https://img.leboncoin.fr/api/v1/lbcpb1/images/aa/bb/cc.jpg",
            "https://img.leboncoin.fr/api/v1/lbcpb1/images/dd/ee/ff.jpg",
            "https://img.leboncoin.fr/api/v1/lbcpb1/images/gg/hh/ii.jpg",
        ],
        "urls_large": [
            "https://img.leboncoin.fr/api/v1/lbcpb1/images/aa/bb/cc.jpg?rule=ad-large",
            "https://img.leboncoin.fr/api/v1/lbcpb1/images/dd/ee/ff.jpg?rule=ad-large",
            "https://img.leboncoin.fr/api/v1/lbcpb1/images/gg/hh/ii.jpg?rule=ad-large",
        ],
        "urls_thumb": [
            "https://img.leboncoin.fr/api/v1/lbcpb1/images/aa/bb/cc.jpg?rule=ad-thumb",
        ],
    },
    "attributes": [
        {"key": "brand", "key_label": "Marque", "value": "renault", "value_label": "Renault", "values_label": ["Renault"]},
        {"key": "model", "key_label": "Modèle", "value": "clio", "value_label": "Clio", "values_label": ["Clio"]},
        {"key": "regdate", "key_label": "Année modèle", "value": "2015", "value_label": "2015", "values_label": ["2015"]},
        {"key": "mileage", "key_label": "Kilométrage", "value": "120000", "value_label": "120 000 km", "values_label": ["120 000 km"]},
        {"key": "fuel", "key_label": "Énergie", "value": "2", "value_label": "Diesel", "values_label": ["Diesel"]},
        {"key": "gearbox", "key_label": "Boîte de vitesse", "value": "1", "value_label": "Manuelle", "values_label": ["Manuelle"]},
        # Realistic edge case: value_label null, values_label present
        {"key": "doors", "key_label": "Nombre de portes", "value": "5", "value_label": None, "values_label": ["5"]},
        # Edge case: missing key_label, only key
        {"key": "color", "value": "blanc", "value_label": "Blanc", "values_label": ["Blanc"]},
        # Edge case: list value with multiple entries
        {"key": "options", "key_label": "Options", "value": None, "value_label": None, "values_label": ["Climatisation", "GPS", "Bluetooth"]},
        # Edge case: entirely empty attribute (should be skipped)
        {"key": "empty", "key_label": "Vide", "value": None, "value_label": None, "values_label": []},
    ],
    "location": {
        "country_id": "FR",
        "region_id": "12",
        "region_name": "Pays de la Loire",
        "department_id": "44",
        "department_name": "Loire-Atlantique",
        "city_label": "Nantes 44000",
        "city": "Nantes",
        "zipcode": "44000",
        "lat": 47.218371,
        "lng": -1.553621,
        "source": "city",
        "provider": "here",
        "is_shape": False,
    },
    "owner": {
        "store_id": "",
        "user_id": "ab12cd34-ef56-7890-abcd-ef1234567890",
        "type": "private",
        "name": "Jean D.",
        "no_salesmen": True,
    },
    "options": {
        "has_option": False,
        "booster": False,
        "photosup": False,
        "urgent": False,
        "gallery": False,
        "sub_toplist": False,
        "ad_exposition": False,
    },
    "has_phone": True,
}


AD_MINIMAL = {
    "list_id": 1111111111,
    "subject": "Annonce minimale",
    "url": "https://www.leboncoin.fr/ad/1111111111",
}


AD_PRO_WITH_STORE = {
    "list_id": 9999999999,
    "subject": "iPhone 14 Pro 256Go",
    "body": "Reconditionné grade A, garantie 1 an.",
    "url": "https://www.leboncoin.fr/telephonie/9999999999.htm",
    "price": [799],
    "first_publication_date": "2026-05-29 09:00:00",
    "category_name": "Téléphonie",
    "images": {
        "nb_images": 1,
        "thumb_url": "https://img.leboncoin.fr/api/v1/lbcpb1/images/xx/yy/zz.jpg?rule=ad-thumb",
        # No urls / urls_large — only thumb available
    },
    "location": {
        "country_id": "FR",
        "region_name": "Île-de-France",
        "city": "Paris",
        "zipcode": "75001",
        "lat": 48.8566,
        "lng": 2.3522,
    },
    "owner": {
        "store_id": "store-42",
        "type": "pro",
        "name": "MobileShop",
    },
    "attributes": [],
}


SEARCH_PAYLOAD = {
    "total": 2,
    "total_all": 12345,
    "total_active": 12000,
    "ads": [AD_FULL, AD_PRO_WITH_STORE],
}


SEARCH_PAYLOAD_EMPTY = {
    "total": 0,
    "ads": [],
}


NEXT_DATA_DETAIL = {
    "props": {
        "pageProps": {
            "ad": AD_FULL,
            "relatedAds": [AD_MINIMAL],
        }
    },
    "page": "/voitures/[list_id].htm",
    "buildId": "abc123",
}
