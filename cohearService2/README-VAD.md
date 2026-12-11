# Echtes VAD/Endpointing für Wyoming

Dieses Ergänzungspaket fügt dem cohear Transcription Service serverseitiges Silero-VAD hinzu.

## Verhalten

- verarbeitet Wyoming-Audio als 16 kHz, 16 Bit, Mono PCM
- sendet `voice-started` nach bestätigtem Sprachbeginn
- sendet `voice-stopped` nach Stille
- transkribiert nach dem Endpoint sofort, ohne auf `audio-stop` zu warten
- ignoriert nach dem Endpoint weitere Audio-Chunks bis zum regulären `audio-stop`
- meldet in `info`: `requires_external_vad=false`
- erzwingt ein maximales Äußerungslimit als Schutz gegen offene Streams

## Integration

1. Dateien in den vorhandenen Projektordner kopieren.
2. Der bestehende Gateway muss intern `POST /internal/transcribe/pcm` anbieten und Rohdaten in 16-kHz-s16le-mono annehmen.
3. Falls der Endpunkt anders heißt, `COHEAR_TRANSCRIBE_PCM_URL` in `compose.vad.yaml` ändern.
4. Starten:

```bash
cp .env.vad.example .env.vad
docker compose --env-file .env.vad -f compose.yaml -f compose.vad.yaml up -d --build
```

## Parameter

- `VAD_THRESHOLD`: allgemeine Silero-Schwelle
- `VAD_START_THRESHOLD`: Schwelle für Sprachbeginn
- `VAD_END_THRESHOLD`: Hysterese-Schwelle während laufender Sprache
- `VAD_MIN_SPEECH_MS`: Mindestdauer, bevor Sprache bestätigt wird
- `VAD_ENDPOINT_SILENCE_MS`: Stille nach Sprache bis Endpoint
- `VAD_MIN_UTTERANCE_MS`: Mindestdauer eines Kommandos
- `VAD_MAX_UTTERANCE_MS`: Zwangsabschluss bei offenen Streams

Empfohlener Startwert für Home Assistant ist 700 ms Endpoint-Stille. Für kurze Kommandos sind 500-700 ms meist reaktionsschnell; bei natürlichen Sprechpausen eher 800-1200 ms testen.

## Test

In Home Assistant den Wyoming-Dienst mit Host und Port des RZ hinzufügen. Im Log sollten beim Sprechen `voice-started`, danach `voice-stopped` und unmittelbar die Transkription erscheinen.

## Hinweis zur Audio-Normalisierung

Wyoming liefert typischerweise PCM. Dieses VAD-Modul verlangt absichtlich 16 kHz/s16le/mono. Komprimierte Formate bleiben Aufgabe des REST-/WebSocket-Gateways und werden dort mit FFmpeg normalisiert.
