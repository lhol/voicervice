# cohear Transcription Service mit echten Live-Teiltranskripten

Der Gateway nutzt den nativen Stream-Endpunkt von `cohear_server`. Das Modell bleibt geladen. Bei eintreffendem Audio liefert der Dienst fortlaufend `final`, `stable` und `tentative` statt erst nach `stop` ein Batch-Ergebnis zu erzeugen.

## Voraussetzungen

- Docker Engine und Docker Compose
- `cohear_server` im Host-Verzeichnis `./bin`
- Modell unter `./models/cohere-transcribe-2.0-nano` oder `./models/cohere-transcribe-2.0`
- Für GPU: NVIDIA-Treiber und NVIDIA Container Toolkit

## Setup

```bash
cp .env.example .env
./scripts/download-model.sh nano
chmod 0755 bin/cohear_server
docker compose up -d --build
```

GPU:

```bash
docker compose -f compose.yaml -f compose.gpu.yaml up -d --build
```

Das Compose-Projekt baut für `cohear_server` ein kleines Ubuntu-24.04-Runtime-Image. Das CPU- oder CUDA-Binary wird schreibgeschützt aus `./bin` eingebunden.

## Batch-API für WAV und komprimierte Dateien

```bash
curl --fail --show-error \
  -H "Authorization: Bearer change-me" \
  -F "file=@aufnahme.m4a" \
  -F "language=de" \
  -F "filter_profile=none" \
  http://127.0.0.1:8088/v1/audio/transcriptions
```

FFmpeg decodiert WAV, MP3, AAC/M4A, FLAC, OGG/Opus, WebM und weitere unterstützte Formate.

## WebSocket-Live-API

Verbindung:

```text
ws://SERVER:8088/v1/audio/live?token=change-me
```

Die erste Nachricht ist JSON:

```json
{"format":"f32le","sample_rate":16000,"language":"de","mode":"verbatim"}
```

Danach folgen binäre Audioframes. Unterstützte Streamformate:

- `f32le`, bevorzugt: Mono float32
- `s16le`: Mono PCM16
- `wav`
- `mp3`
- `webm`
- `ogg` oder `opus`

Zum Beenden:

```json
{"event":"stop"}
```

Antwortereignisse:

- `ready`: Stream wurde im cohear-Backend angelegt
- `partial`: fortlaufender Stand mit `final`, `stable`, `tentative`, `text`, `lag_seconds` und `passes`
- `final`: endgültiges Transkript nach Abschluss des Backend-Streams
- `error`: Fehlerbeschreibung

Bedeutung:

- `final`: bereits abgeschlossener Text, der nicht mehr geändert wird
- `stable`: Wörter, auf die sich die letzten beiden Inferenzdurchläufe geeinigt haben
- `tentative`: neueste Wörter, die sich noch ändern können

## Browser-Test

```javascript
const ws = new WebSocket("ws://127.0.0.1:8088/v1/audio/live?token=change-me");
ws.onopen = () => ws.send(JSON.stringify({format: "webm", sample_rate: 48000, language: "de"}));
ws.onmessage = event => console.log(JSON.parse(event.data));

const media = await navigator.mediaDevices.getUserMedia({audio: true});
const recorder = new MediaRecorder(media, {mimeType: "audio/webm;codecs=opus"});
recorder.ondataavailable = async event => {
  if (event.data.size && ws.readyState === WebSocket.OPEN) ws.send(await event.data.arrayBuffer());
};
recorder.start(100);

// später:
// recorder.stop();
// ws.send(JSON.stringify({event: "stop"}));
```

## Latenz

`STREAM_SEND_BYTES=6400` entspricht 100 ms Mono-float32 bei 16 kHz. Kleinere Werte erhöhen die Request-Zahl; größere Werte erhöhen die Latenz. Das native cohear-Backend entscheidet selbst, wann ein neuer Inferenzdurchlauf sinnvoll ist.

## Geräuschfilter

Batch-Uploads unterstützen `none`, `light`, `voice` und `aggressive`. Beim Live-Pfad ist standardmäßig kein zusätzlicher Filter aktiv, um Latenz und Sprachverfälschung gering zu halten. Für Live-Mikrofone zuerst die clientseitige Echo-Unterdrückung und automatische Pegelregelung nutzen. Serverfilter sollten anhand echter Aufnahmen gegen die Wortfehlerrate getestet werden.

## RZ-Empfehlung

- Gateway und `cohear_server` nur im internen Docker-Netz betreiben.
- Extern ausschließlich den Gateway-Port über Traefik veröffentlichen.
- WebSockets in Traefik erlauben und TLS verwenden.
- `API_TOKEN` als Secret bereitstellen, nicht ins Repository committen.
- Mit Nano/CUDA/BF16 beginnen; INT8 erst nach einem Qualitätsvergleich aktivieren.
