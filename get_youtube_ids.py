import re
import requests

CHANNELS = [
    ("Citizen TV Kenya", "https://www.youtube.com/@CitizenTVKe"),
    ("NTV Kenya", "https://www.youtube.com/@ntvkenya"),
    ("KTN News Kenya", "https://www.youtube.com/@KTNNewsKenya"),
    ("K24 TV", "https://www.youtube.com/@K24TV"),
    ("Spice FM Kenya", "https://www.youtube.com/@SpiceFMKE"),
    ("TV47 Kenya", "https://www.youtube.com/@TV47Kenya"),
    ("Africa Uncensored", "https://www.youtube.com/@AfricaUncensored"),
    ("Kameme TV", "https://www.youtube.com/@KamemeTV"),
    ("Inooro TV", "https://www.youtube.com/@InooroTV"),
    ("Lynn Ngugi", "https://www.youtube.com/@LynnNgugi"),
]

headers = {
    "User-Agent": "Mozilla/5.0"
}

for name, url in CHANNELS:
    try:
        r = requests.get(url, headers=headers, timeout=20)
        html = r.text

        match = re.search(r'"channelId":"(UC[^"]+)"', html)
        channel_id = match.group(1) if match else "NOT_FOUND"

        print(f'{name}: {channel_id}')

    except Exception as e:
        print(f'{name}: ERROR - {e}')
