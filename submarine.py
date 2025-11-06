import soundfile as sf
import numpy as np
import sounddevice as sd
from pythonosc import udp_client
import threading
import keyboard
import random
import warnings
import requests
import time

try:
    import aubio
except ImportError:
    warnings.warn("La librería 'aubio' no está instalada")
    raise

# Configuración de red y de Wikipedia

CLIENT_IP = "127.0.0.1"
PORT_AUDIO = 5005
PORT_WIKI = 5006
client_audio = udp_client.SimpleUDPClient(CLIENT_IP, PORT_AUDIO)
client_wiki = udp_client.SimpleUDPClient(CLIENT_IP, PORT_WIKI) 

# Mapeo de índices de imagen a nombres de Wikipedia
IMAGE_MAP = {
    0: "Pez", 1: "Pulpo", 2: "Cangrejo", 3: "Camarón", 4: "Hippocampus", 5: "Tortuga marina"
}
WIKI_URL_BASE = "https://es.wikipedia.org/api/rest_v1/page/summary/"

# Cargar y leer archivo de audio
filename = "WAV-the-marias-ride.wav"
data, samplerate = sf.read(filename)

# Detección de beats automática
beat_samples = []
try:
    # Parámetros estándar de Aubio: Ventana (win_s) y Solapamiento (hop_s)
    win_s = 1024
    hop_s = 512
    
    # 1. Crear el objeto fuente de audio (utiliza el archivo)
    s = aubio.source(filename, samplerate, hop_s)
    
    # 2. Crear el objeto de detección de tempo. Usamos 'default' como método.
    o = aubio.tempo("default", win_s, hop_s, samplerate)
    
    # 3. Bucle para procesar el audio y detectar beats
    beats_times = []
    
    while True:
        samples, read = s()
        # La función o(samples) devuelve True cuando se detecta un beat
        is_beat = o(samples)
        
        if is_beat:
            # Almacenamos el tiempo del beat en segundos
            beats_times.append(o.get_last_s())
            
        if read < hop_s:
            break

    # 4. Convertir los tiempos (segundos) a índices de muestra (samples)
    beat_samples = [int(t * samplerate) for t in beats_times]
    
    if not beat_samples:
        warnings.warn("aubio no detectó beats.")
        
except aubio.no_source_error:
    warnings.warn("Error aubio: No se pudo abrir el archivo de audio. Verifique el path.")
except Exception as e:
    warnings.warn(f"Error en aubio beat detection: {e}")
    beat_samples = []

# Fallback
use_bpm_fallback = False
bpm = 110 # BPM manual de respaldo
if len(beat_samples) == 0:
    use_bpm_fallback = True
    print(f"ADVERTENCIA: Usando BPM manual ({bpm}) como fallback.")
    samples_per_beat = int((60 / bpm) * samplerate)
    total_samples = len(data)
    beat_samples = list(range(0, total_samples, samples_per_beat))

# Estado y controles
is_playing = True
current_image_index = 0
switch_index = 0
beat_ptr = 0
if len(beat_samples) == 0:
    # Fallback extremo
    beat_samples = [i * samplerate for i in range(0, int(len(data)/samplerate)+1)]

# Funciones de Wikipedia

def fetch_and_send_wiki(animal_name):
    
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
            
            # El switch se mueve en cada beat
            switch_index = (switch_index + 1) % 6 
            client_audio.send_message("/switch", switch_index)
            
            # 1. Incrementación del índice de la foto que cambia en cada beat
            current_image_index = (current_image_index + 1) % 6 
            
            # 2. Envío del nuevo indice de la foto de los animales
            client_audio.send_message("/current_photo", current_image_index) 
            
            # 3. Se ejecuta la búsqueda asincrónica para el puerto 5006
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