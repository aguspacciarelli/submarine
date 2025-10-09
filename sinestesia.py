import soundfile as sf
import numpy as np
import sounddevice as sd
from pythonosc import udp_client
import threading
import keyboard
import random
# import librosa # Lo comentamos para evitar dependencias conflictivas, aunque no se usa directamente en el callback
import warnings
import requests # Necesario para la API REST de Wikipedia

# --- CONFIGURACIÓN DE RED Y ARCHIVO ---

# Config cliente OSC
client = udp_client.SimpleUDPClient("127.0.0.1", 5005) # Puerto de envío a TouchDesigner

# Cargar y leer archivo de audio
filename = "WAV-the-marias-no-one-noticed.wav"
data, samplerate = sf.read(filename)

# Mapeo de índices de imagen a nombres de Wikipedia
IMAGE_MAP = {
    0: "Pez",
    1: "Pulpo",
    2: "Cangrejo",
    3: "Camarón",
    4: "Hippocampus",
    5: "Tortuga marina"
}
WIKI_URL_BASE = "https://es.wikipedia.org/api/rest_v1/page/summary/"

# --- PREPROCESAMIENTO DE AUDIO (Solo para Fallback) ---

# Convertir a mono si es estéreo (Necesario para calcular la longitud total)
if data.ndim > 1:
    y_for_beats = np.mean(data, axis=1)
else:
    y_for_beats = data

# Detectar beats con librosa (SECCIÓN DESACTIVADA)
beat_samples = [] # Inicializamos vacía para forzar el fallback
try:
    # --------------------------------------------------------------------------
    # tempo, beat_frames = librosa.beat.beat_track(y=y_for_beats, sr=samplerate) Comentamos la llamada a librosa.beat.beat_track para evitar el error de SciPy.
    if len(beat_samples) == 0:
        warnings.warn("Detección de beats desactivada. Usando BPM manual de 98.")
except Exception as e:
    # warnings.warn(f"Error en librosa beat detection: {e}") # Comentamos el warning, ya es conocido
    beat_samples = [] # Si ocurre cualquier error, queda vacia para usar un fallback

# --- FALLBACK DE BPM MANUAL ---

use_bpm_fallback = True # Forzado a True ya que librosa está desactivado
bpm = 98 # Beats por minuto manuales
samples_per_beat = int((60 / bpm) * samplerate)
total_samples = len(data)
beat_samples = list(range(0, total_samples, samples_per_beat)) # Crea un beat sample-perfect cada 98 BPM

# --- ESTADO Y CONTROLES ---

is_playing = True
switch_positions_to_change = [0, 2, 4] # Posiciones del switch donde quiero que cambie la foto
current_image_index = 0 # Índice de la imagen actual que se va a mostrar en TD
switch_index = 0 # Posición actual del switch en TD
beat_ptr = 0 # Puntero para disparar el siguiente beat

if len(beat_samples) == 0:
    beat_samples = [i * samplerate for i in range(0, int(len(data)/samplerate)+1)]

# --- FUNCIONES ADICIONALES ---

# Función para buscar en Wikipedia y enviar el texto a TouchDesigner
def fetch_and_send_wiki(animal_name):
    # La API de Wikipedia requiere un User-Agent. Usa tu correo o nombre de proyecto.
    headers = {
        'User-Agent': 'Agustina Pacciarelli (agustina.pacciarelli@gmail.com)' 
        # IMPORTANTE: Reemplaza "tu_nombre_o_correo@ejemplo.com" con una identificación real.
    }
    
    url = f"{WIKI_URL_BASE}{animal_name}"
    
    try:
        # Pasa el diccionario de headers a la función requests.get()
        response = requests.get(url, headers=headers, timeout=5)
        response.raise_for_status() 
        data = response.json()
        
        # El resumen de Wikipedia está en la clave 'extract'
        extract = data.get("extract", f"No se encontró resumen para {animal_name}.")
        
        # Si el extract es muy corto (ej: menos de 50 caracteres), podría ser un error.
        if len(extract) < 50:
             extract = data.get("description", "Descripción no disponible.") + " " + extract
        
        # Enviamos el texto a TouchDesigner
        client.send_message("/wiki_text", extract)
        print(f"INFO: Enviado resumen de Wikipedia para: {animal_name}")
        
    except requests.exceptions.RequestException as e:
        error_msg = f"Error al consultar Wikipedia para {animal_name}: {e}"
        client.send_message("/wiki_text", error_msg)
        print(error_msg)
    except Exception as e:
        error_msg = f"Error general procesando Wikipedia: {e}"
        client.send_message("/wiki_text", error_msg)
        print(error_msg)


# Control de audio
def toggle_play_pause():
    global is_playing
    while True:
        keyboard.wait("space")
        is_playing = not is_playing
        print("Reproducción:", "ON" if is_playing else "PAUSA")

threading.Thread(target=toggle_play_pause, daemon=True).start()

# --- CALLBACK DE AUDIO ---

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
        
        # --- CÁLCULO Y ENVÍO DE RMS ---
        rms = np.sqrt(np.mean(block**2))
        client.send_message("/audio/rms", float(rms))

        # --- DETECCIÓN DE BEATS (FALLBACK) Y CAMBIO DE IMAGEN/WIKIPEDIA ---
        while beat_ptr < len(beat_samples) and callback.pos + frames >= beat_samples[beat_ptr]:
            switch_index = (switch_index + 1) % 6
            client.send_message("/switch", switch_index)

            if switch_index in switch_positions_to_change:
                client.send_message("/current_photo", current_image_index) # Envía el índice de la foto a TD
                
                # Obtener nombre del animal y buscar en Wikipedia (Se ejecuta en un hilo)
                animal_name = IMAGE_MAP.get(current_image_index, "Animal Desconocido")
                threading.Thread(target=fetch_and_send_wiki, args=(animal_name,), daemon=True).start()
                
                current_image_index = (current_image_index + 1) % 6 # Incrementa el índice de la imagen
                
            # Envío de Seed Aleatorio (Para efectos visuales)
            client.send_message("/noise5/seed", random.randint(0, 1000))

            beat_ptr += 1

        # --- ENVÍO DE AMPLITUD DE NOISE 2 ---
        amp = np.interp(rms, [0, 0.2], [0.05, 0.15])
        client.send_message("/noise2/amp", float(amp))

    callback.pos += frames

callback.pos = 0

# --- INICIO DEL STREAM DE AUDIO ---

channels = 1 if data.ndim == 1 else data.shape[1]
with sd.OutputStream(samplerate=samplerate, channels=channels, callback=callback):
    print("Reproducción iniciada. Presiona ESPACIO para pausar/reanudar.")
    while callback.pos < len(data):
        sd.sleep(100)