import soundfile as sf
import numpy as np
import sounddevice as sd
from pythonosc import udp_client
import threading
import keyboard
import random
import librosa
import warnings
import requests
import time

# --- CONFIGURACIÓN DE RED Y WIKIPEDIA ---

CLIENT_IP = "127.0.0.1"
PORT_AUDIO = 5005
PORT_WIKI = 5006
client_audio = udp_client.SimpleUDPClient(CLIENT_IP, PORT_AUDIO)
client_wiki = udp_client.SimpleUDPClient(CLIENT_IP, PORT_WIKI) 

# Mapeo de índices de imagen a nombres de Wikipedia
IMAGE_MAP = {
    0: "Pez", 1: "Pulpo", 2: "Camarón", 3: "Cangrejo", 4: "Hippocampus", 5: "Tortuga marina"
}
WIKI_URL_BASE = "https://es.wikipedia.org/api/rest_v1/page/summary/"

# Cargar y leer archivo de audio
filename = "WAV-the-marias-no-one-noticed.wav"
data, samplerate = sf.read(filename)

# Convertir a mono para detección de beats
if data.ndim > 1:
    y_for_beats = np.mean(data, axis=1)
else:
    y_for_beats = data

# Detectar beats con librosa
beat_samples = None
try:
    #tempo, beat_frames = librosa.beat.beat_track(y=y_for_beats, sr=samplerate)
    #beat_samples = librosa.frames_to_samples(beat_frames)
    #beat_samples = beat_samples.astype(int).tolist()
    if len(beat_samples) == 0:
        warnings.warn("librosa no detectó beats. Usá BPM manual o el fallback.")
except Exception as e:
    warnings.warn(f"Error en librosa beat detection: {e}")
    beat_samples = []

# Fallback
use_bpm_fallback = False
bpm = 98
if len(beat_samples) == 0:
    use_bpm_fallback = True
    samples_per_beat = int((60 / bpm) * samplerate)
    total_samples = len(data)
    beat_samples = list(range(0, total_samples, samples_per_beat))

# Estado y controles

is_playing = True
# Se elimina switch_positions_to_change ya que la sincronización es total.
current_image_index = 0
switch_index = 0
beat_ptr = 0
if len(beat_samples) == 0:
    beat_samples = [i * samplerate for i in range(0, int(len(data)/samplerate)+1)]

# Funciones de Wikipedia

def fetch_and_send_wiki(animal_name):
    """Busca el nuevo texto y lo envía al puerto 5006 (Texto)."""
    
    # Búsqueda
    headers = {'User-Agent': 'Agustina Pacciarelli (agustina.pacciarelli@gmail.com)'}
    url = f"{WIKI_URL_BASE}{animal_name}"
    
    try:
        response = requests.get(url, headers=headers, timeout=5)
        response.raise_for_status() 
        data = response.json()
        extract = data.get("extract", f"No se encontró resumen para {animal_name}.")
        
        if len(extract) < 50:
             extract = data.get("description", "Descripción no disponible.") + " " + extract
        
        # Enviar al puerto 5006
        client_wiki.send_message("/wiki_text", extract)
        print(f"INFO: Enviado resumen de Wikipedia para: {animal_name} al puerto {PORT_WIKI}")
        
    except requests.exceptions.RequestException as e:
        error_msg = f"/wiki_text ERROR al consultar: {e}"
        client_wiki.send_message("/wiki_text", error_msg)
        print(error_msg)
    except Exception as e:
        error_msg = f"/wiki_text ERROR GENERAL: {e}"
        client_wiki.send_message("/wiki_text", error_msg)
        print(error_msg)


# Control de audio
def toggle_play_pause():
    global is_playing
    while True:
        keyboard.wait("space")
        is_playing = not is_playing
        print("Reproducción:", "ON" if is_playing else "PAUSA")

threading.Thread(target=toggle_play_pause, daemon=True).start()

# Callback principal
def callback(outdata, frames, time_info, status):
    global data, samplerate, is_playing
    global switch_index, current_image_index, beat_ptr, beat_samples 

    block = data[callback.pos:callback.pos + frames]
    if len(block) < frames:
        raise sd.CallbackStop()

    if not is_playing:
        outdata[:] = np.zeros_like(block)
    else:
        outdata[:] = block
        
        # Envío de RMS y parámetros al puerto 5005
        rms = np.sqrt(np.mean(block**2))
        client_audio.send_message("/audio/rms", float(rms))
        amp = np.interp(rms, [0, 0.2], [0.05, 0.15])
        client_audio.send_message("/noise2/amp", float(amp))

        # Detección de beats y cambio de imagen
        while beat_ptr < len(beat_samples) and callback.pos + frames >= beat_samples[beat_ptr]:
            
            # El switch siempre se mueve en cada beat
            switch_index = (switch_index + 1) % 6 
            client_audio.send_message("/switch", switch_index)

            # -----------------------------------------------------------
            # SINCRONIZACIÓN TOTAL: LÓGICA DE FOTO Y WIKIPEDIA
            # ESTO SE EJECUTA EN CADA BEAT
            # -----------------------------------------------------------
            
            # 1. Incrementamos el índice de la foto (Cambia en cada beat)
            current_image_index = (current_image_index + 1) % 6 
            
            # 2. ENVIAMOS EL NUEVO ÍNDICE DE FOTO (Puerto 5005)
            client_audio.send_message("/current_photo", current_image_index) 
            
            # 3. EJECUTAMOS BÚSQUEDA ASÍNCRONA (Puerto 5006)
            animal_name = IMAGE_MAP.get(current_image_index, "Animal Desconocido")
            
            # Iniciamos la nueva búsqueda de Wikipedia en un hilo separado
            threading.Thread(target=fetch_and_send_wiki, args=(animal_name,), daemon=True).start()

            # Envío de seed aleatorio (Puerto 5005)
            client_audio.send_message("/noise5/seed", random.randint(0, 1000))

            beat_ptr += 1

    callback.pos += frames

callback.pos = 0

# Inicio de stream de audio

channels = 1 if data.ndim == 1 else data.shape[1]
with sd.OutputStream(samplerate=samplerate, channels=channels, callback=callback):
    print("Reproducción iniciada. Presiona ESPACIO para pausar/reanudar.")
    while callback.pos < len(data):
        time.sleep(0.1)