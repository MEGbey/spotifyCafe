from flask import Flask, render_template, redirect, url_for, session, request, jsonify
import spotipy
from spotipy.oauth2 import SpotifyOAuth
import time
from dotenv import load_dotenv
import os
load_dotenv()

app = Flask(__name__)
app.secret_key = "kafe_super_gizli_2024_anahtar"

# --- AYARLAR ---
CLIENT_ID = os.getenv("SPOTIFY_CLIENT_ID")
CLIENT_SECRET = os.getenv("SPOTIFY_CLIENT_SECRET")

app.secret_key = os.getenv("FLASK_SECRET_KEY")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD")

COOLDOWN_COUNT = 15
IP_COOLDOWN_SECONDS = 200

blacklist = []
recently_played = []  # Çalınan şarkılar
pending_queue = []    # Sıraya eklenmiş ama henüz çalmamış
ip_last_added = {}

def get_spotify_oauth():
    return SpotifyOAuth(
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        redirect_uri=REDIRECT_URI,
        scope="user-modify-playback-state user-read-playback-state user-top-read"
    )

def get_valid_token():
    token_info = session.get('token_info', None)
    if not token_info:
        return None
    now = int(time.time())
    if token_info['expires_at'] - now < 60:
        sp_oauth = get_spotify_oauth()
        token_info = sp_oauth.refresh_access_token(token_info['refresh_token'])
        session['token_info'] = token_info
    return token_info

def get_spotify_client():
    token_info = get_valid_token()
    if not token_info:
        return None
    return spotipy.Spotify(auth=token_info['access_token'])

def get_client_ip():
    if request.headers.get('X-Forwarded-For'):
        return request.headers.get('X-Forwarded-For').split(',')[0].strip()
    return request.remote_addr

def get_combined_cooldown(track_key):
    """recently_played + pending_queue penceresinde kaç şarkı sonra eklenebilir."""
    combined = recently_played + pending_queue
    window = combined[-COOLDOWN_COUNT:]  # Son COOLDOWN_COUNT şarkı
    reversed_window = list(reversed(window))
    for i, t in enumerate(reversed_window):
        if t['key'] == track_key:
            # i=0 → az önce eklendi → COOLDOWN_COUNT şarkı geçmeli
            # i=14 → 14 şarkı önce eklendi → 1 şarkı daha geçmeli
            return COOLDOWN_COUNT - i
    return 0

def get_ip_cooldown_remaining(ip):
    if ip not in ip_last_added:
        return 0
    elapsed = int(time.time()) - ip_last_added[ip]
    return max(0, IP_COOLDOWN_SECONDS - elapsed)

@app.route('/')
def home():
    token_info = get_valid_token()
    logged_in = token_info is not None
    admin_logged_in = session.get('admin_logged_in', False)
    return render_template('index.html', logged_in=logged_in, admin_logged_in=admin_logged_in)

@app.route('/admin', methods=['GET', 'POST'])
def admin_login():
    if session.get('admin_logged_in'):
        return redirect(url_for('admin_panel'))
    if request.method == 'POST':
        password = request.form.get('password')
        if password == ADMIN_PASSWORD:
            session['admin_logged_in'] = True
            return redirect(url_for('admin_panel'))
        return render_template('admin_login.html', error="Hatalı şifre!")
    return render_template('admin_login.html', error=None)

@app.route('/admin/login', methods=['POST'])
def admin_login_ajax():
    password = request.form.get('password')
    if password == ADMIN_PASSWORD:
        session['admin_logged_in'] = True
        return jsonify({"success": True})
    return jsonify({"success": False})

@app.route('/admin/panel')
def admin_panel():
    if not session.get('admin_logged_in'):
        return redirect(url_for('admin_login'))
    token_info = get_valid_token()
    spotify_connected = token_info is not None
    return render_template('admin_panel.html', spotify_connected=spotify_connected)

@app.route('/admin/logout')
def admin_logout():
    session.pop('admin_logged_in', None)
    return redirect(url_for('home'))

@app.route('/admin/blacklist', methods=['GET', 'POST', 'DELETE'])
def manage_blacklist():
    if not session.get('admin_logged_in'):
        return jsonify({"error": "Yetkisiz"}), 403
    if request.method == 'POST':
        item = request.form.get('item', '').strip()
        if item and item.lower() not in [x.lower() for x in blacklist]:
            blacklist.append(item)
        return jsonify({"success": True, "blacklist": blacklist})
    if request.method == 'DELETE':
        item = request.form.get('item')
        if item in blacklist:
            blacklist.remove(item)
        return jsonify({"success": True, "blacklist": blacklist})
    return jsonify({"blacklist": blacklist})

@app.route('/login')
def login():
    if not session.get('admin_logged_in'):
        return jsonify({"error": "Yetkisiz erişim!"}), 403
    sp_oauth = get_spotify_oauth()
    return redirect(sp_oauth.get_authorize_url())

@app.route('/callback')
def callback():
    sp_oauth = get_spotify_oauth()
    code = request.args.get('code')
    token_info = sp_oauth.get_access_token(code)
    session['token_info'] = token_info
    return redirect(url_for('admin_panel'))

@app.route('/cooldown_status')
def cooldown_status():
    ip = get_client_ip()
    remaining = get_ip_cooldown_remaining(ip)
    return jsonify({"remaining": remaining, "can_add": remaining == 0})

@app.route('/search')
def search():
    token_info = get_valid_token()
    if not token_info:
        return jsonify({"error": "Sistem henüz başlatılmadı."}), 400
    query = request.args.get('q')
    if not query:
        return jsonify({"error": "Arama terimi eksik"}), 400

    sp = spotipy.Spotify(auth=token_info['access_token'])
    results = sp.search(q=query, type='track', limit=10)
    tracks = []

    for item in results['tracks']['items']:
        name = item['name']
        artist = item['artists'][0]['name']
        track_key = f"{name.lower()}||{artist.lower()}"

        is_blacklisted = False
        for forbidden in blacklist:
            forbidden_clean = forbidden.lower().strip()
            if forbidden_clean and (forbidden_clean in name.lower() or forbidden_clean in artist.lower()):
                is_blacklisted = True
                break
        if is_blacklisted:
            continue

        tracks.append({
            'name': name,
            'artist': artist,
            'uri': item['uri'],
            'image': item['album']['images'][0]['url'] if item['album']['images'] else '',
            'cooldown': get_combined_cooldown(track_key)
        })

    return jsonify({"tracks": tracks})

@app.route('/add_to_queue', methods=['POST'])
def add_to_queue():
    token_info = get_valid_token()
    if not token_info:
        return jsonify({"error": "Sistem aktif değil."}), 401

    ip = get_client_ip()

    if not session.get('admin_logged_in'):
        ip_remaining = get_ip_cooldown_remaining(ip)
        if ip_remaining > 0:
            mins = ip_remaining // 60
            secs = ip_remaining % 60
            sure = f"{mins} dakika {secs} saniye" if mins > 0 else f"{secs} saniye"
            return jsonify({
                "error": f"⏳ Çok sık ekleme yapıyorsun! {sure} sonra tekrar ekleyebilirsin.",
                "ip_cooldown": ip_remaining
            }), 429

    track_uri = request.form.get('track_uri')
    track_name = request.form.get('track_name', '')
    track_artist = request.form.get('track_artist', '')
    track_key = f"{track_name.lower()}||{track_artist.lower()}"

    remaining = get_combined_cooldown(track_key)
    if remaining > 0:
        return jsonify({
            "error": f"⛔ Bu şarkı yakın zamanda eklendi! {remaining} şarkı sonra tekrar eklenebilir."
        }), 429

    sp = spotipy.Spotify(auth=token_info['access_token'])
    try:
        sp.add_to_queue(track_uri)

        # Sıraya eklendi → pending_queue'ya ekle
        pending_queue.append({'key': track_key, 'name': track_name, 'artist': track_artist})
        if len(pending_queue) > 100:
            pending_queue.pop(0)

        if not session.get('admin_logged_in'):
            ip_last_added[ip] = int(time.time())

        return jsonify({"message": f"🎵 {track_name} sıraya eklendi!"})
    except Exception as e:
        return jsonify({"error": "Spotify'da aktif bir cihaz bulunamadı!"}), 400

@app.route('/top_tracks')
def top_tracks():
    token_info = get_valid_token()
    if not token_info:
        return jsonify({"error": "Sistem aktif değil"}), 401
    sp = spotipy.Spotify(auth=token_info['access_token'])
    try:
        results = sp.current_user_top_tracks(limit=5, time_range='short_term')
        tracks = []
        for item in results['items']:
            name = item['name']
            artist = item['artists'][0]['name']
            track_key = f"{name.lower()}||{artist.lower()}"
            tracks.append({
                "name": name,
                "artist": artist,
                "image": item['album']['images'][0]['url'] if item['album']['images'] else '',
                "uri": item['uri'],
                "cooldown": get_combined_cooldown(track_key)
            })
        return jsonify({"tracks": tracks})
    except Exception as e:
        return jsonify({"error": str(e)}), 400

@app.route('/player')
def player():
    token_info = get_valid_token()
    if not token_info:
        return jsonify({'current': None, 'queue': []})
    try:
        sp = get_spotify_client()
        current = sp.current_playback()
        queue_data = sp.queue()

        current_track = None
        if current and current.get('item'):
            item = current['item']
            name = item['name']
            artist = item['artists'][0]['name']
            track_key = f"{name.lower()}||{artist.lower()}"

            # ✅ TRIGGER - şarkı değiştiyse otomatik olarak recently_played'e ekle
            if not recently_played or recently_played[-1]['key'] != track_key:
                recently_played.append({'key': track_key, 'name': name, 'artist': artist})
                if len(recently_played) > 100:
                    recently_played.pop(0)
                # pending_queue'dan çıkar (artık çalındı)
                global pending_queue
                pending_queue = [t for t in pending_queue if t['key'] != track_key]
                print(f"[TRIGGER] Yeni şarkı: {name} - {artist} | recently: {len(recently_played)} | pending: {len(pending_queue)}")

            current_track = {
                'name': name,
                'artist': artist,
                'progress_ms': current.get('progress_ms', 0),
                'duration_ms': item.get('duration_ms', 0)
            }

        queue_tracks = []
        if queue_data and queue_data.get('queue'):
            for track in queue_data['queue'][:5]:
                queue_tracks.append({
                    'name': track['name'],
                    'artist': track['artists'][0]['name']
                })

        return jsonify({'current': current_track, 'queue': queue_tracks})
    except Exception as e:
        print(f"Player hatası: {e}")
        return jsonify({'current': None, 'queue': []})

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)