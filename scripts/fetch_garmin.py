import os
import json
import time
from datetime import datetime
from curl_cffi import requests

API_KEY = (os.environ.get("GARMIN_API_KEY") or "").strip()
# サブドメインの自動変換を防ぐため文字列連結で定義
BASE_URL = "https://" + "personal.connectapi." + "garmin.com"
CONNECT_ORIGIN = "https://" + "connect." + "garmin.com"
DATA_FILE = "data/training_data.json"

def api_request(endpoint, method="GET", headers=None, data=None):
    url = f"{BASE_URL}{endpoint}"
    req_headers = {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
        "Origin": CONNECT_ORIGIN,
        "Referer": f"{CONNECT_ORIGIN}/"
    }
    if headers:
        req_headers.update(headers)

    try:
        if method == "POST":
            res = requests.post(url, headers=req_headers, data=data or b"", impersonate="chrome120", timeout=30)
        else:
            res = requests.get(url, headers=req_headers, impersonate="chrome120", timeout=30)

        if res.status_code >= 400:
            print(f"HTTP Error {res.status_code} for {endpoint}: {res.text[:300]}")
            return None

        raw_text = res.text.strip()
        if not raw_text:
            return ""
        try:
            return json.loads(raw_text)
        except json.JSONDecodeError:
            return raw_text
    except Exception as e:
        print(f"Request Error for {endpoint}: {e}")
        return None

def get_access_token():
    res = api_request(
        "/personalapitoken-service/personal-api/personal-api-key/token",
        method="POST",
        headers={"Authorization": f"ApiKey {API_KEY}"},
        data=b""
    )
    if res and isinstance(res, dict) and "access_token" in res:
        return res["access_token"]
    elif res and isinstance(res, str) and len(res) > 10 and not res.startswith("<"):
        return res
    raise RuntimeError(f"アクセストークンの取得に失敗しました。レスポンス先頭: {str(res)[:200]}")

def load_existing_data():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            try:
                return json.load(f)
            except json.JSONDecodeError:
                pass
    return {"last_updated": None, "total_count": 0, "activities": []}

def main():
    if not API_KEY:
        raise ValueError("環境変数 GARMIN_API_KEY が設定されていません。")

    print(f"Connecting to {BASE_URL} ...")
    token = get_access_token()
    print("アクセストークン取得成功！")
    auth_headers = {"Authorization": f"Bearer {token}"}

    existing_data = load_existing_data()
    existing_map = {act["activityId"]: act for act in existing_data.get("activities", [])}

    fetch_limit = 100 if len(existing_map) == 0 else 20
    print(f"Fetching up to {fetch_limit} activities...")

    activities = api_request(
        f"/activitylist-service/activities/search/activities?limit={fetch_limit}&start=0",
        headers=auth_headers
    )

    if not activities or not isinstance(activities, list):
        print(f"アクティビティ一覧の取得結果が想定外です: {type(activities)}")
        return

    new_count = 0
    for act in activities:
        act_id = act.get("activityId")
        act_type = act.get("activityType", {}).get("typeKey", "")

        if "running" not in act_type and "trail" not in act_type and "treadmill" not in act_type:
            continue

        if act_id in existing_map and "laps" in existing_map[act_id]:
            continue

        print(f"Fetching details & laps for activity {act_id}...")
        splits_data = api_request(f"/activity-service/activity/{act_id}/splits", headers=auth_headers)
        detail_data = api_request(f"/activity-service/activity/{act_id}", headers=auth_headers)

        laps = []
        if isinstance(splits_data, dict) and "lapDTOs" in splits_data:
            for idx, lap in enumerate(splits_data["lapDTOs"], 1):
                dist = lap.get("distance", 0)
                dur = lap.get("duration", 0)
                pace_sec = (dur / (dist / 1000.0)) if dist > 0 else 0
                laps.append({
                    "lapIndex": idx,
                    "intensityType": lap.get("intensityType", "ACTIVE"),
                    "distanceMeters": round(dist, 1),
                    "durationSec": round(dur, 1),
                    "avgPaceSecPerKm": round(pace_sec, 1),
                    "avgHR": lap.get("averageHR"),
                    "maxHR": lap.get("maxHR"),
                    "avgCadence": lap.get("averageRunningCadenceInStepsPerMinute")
                })

        summary = detail_data.get("summaryDTO", {}) if isinstance(detail_data, dict) else {}
        dist_m = act.get("distance", 0)
        dur_s = act.get("duration", 0)
        avg_pace_sec = (dur_s / (dist_m / 1000.0)) if dist_m > 0 else 0

        record = {
            "activityId": act_id,
            "activityName": act.get("activityName", "Running"),
            "activityType": act_type,
            "startTimeLocal": act.get("startTimeLocal"),
            "distanceKm": round(dist_m / 1000.0, 2),
            "durationSec": round(dur_s, 1),
            "avgPaceSecPerKm": round(avg_pace_sec, 1),
            "avgHR": act.get("averageHR"),
            "maxHR": act.get("maxHR"),
            "aerobicTE": act.get("aerobicTrainingEffect") or summary.get("trainingEffect"),
            "anaerobicTE": act.get("anaerobicTrainingEffect") or summary.get("anaerobicTrainingEffect"),
            "trainingLoad": act.get("activityTrainingLoad") or summary.get("activityTrainingLoad"),
            "avgCadence": act.get("averageRunningCadenceInStepsPerMinute"),
            "vO2Max": act.get("vO2MaxValue"),
            "elevationGain": act.get("elevationGain"),
            "laps": laps
        }

        existing_map[act_id] = record
        new_count += 1
        time.sleep(0.5)

    sorted_activities = sorted(
        existing_map.values(),
        key=lambda x: x.get("startTimeLocal") or "",
        reverse=True
    )

    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump({
            "last_updated": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "total_count": len(sorted_activities),
            "activities": sorted_activities
        }, f, ensure_ascii=False, indent=2)

    print(f"完了: 新規 {new_count} 件を追加（合計 {len(sorted_activities)} 件）")

if __name__ == "__main__":
    main()
