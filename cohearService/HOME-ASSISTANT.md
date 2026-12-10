# Home Assistant: cohear via Wyoming Protocol

## Datenweg
Home Assistant Assist -> Wyoming TCP :10300 -> Silero VAD/Endpointing -> cohear_server live stream -> Wyoming transcript-start/chunk/stop -> final transcript.

Streaming ist abwaertskompatibel: nach den Teiltranskripten wird immer das normale finale `transcript` gesendet. Clients, die Streaming-Ereignisse nicht anzeigen, erhalten daher weiterhin das Endergebnis.

## RZ starten
1. `.env.example` nach `.env` kopieren und Modell/Binary wie in README.md konfigurieren.
2. `docker compose up -d --build`
3. `docker compose ps`
4. `docker compose logs -f wyoming cohear-engine`

Der fuer Home Assistant relevante TCP-Port ist standardmaessig `10300`. REST/WebSocket bleiben auf `HTTP_PORT`.

## Home Assistant einrichten
Home Assistant und das RZ muessen sich per TCP erreichen koennen.

1. In Home Assistant **Einstellungen -> Geraete & Dienste** oeffnen.
2. **Integration hinzufuegen -> Wyoming Protocol** waehlen.
3. Als Host die IP bzw. den DNS-Namen des RZ eintragen, z. B. `rz.home.arpa`.
4. Port `10300` eintragen.
5. Danach **Einstellungen -> Sprachassistenten** oeffnen.
6. Den gewuenschten Assistenten bearbeiten und den neuen cohear/Wyoming-Dienst als **Sprache-zu-Text** auswaehlen.
7. Assist ueber Telefon oder Voice-Satellite testen.

Hinweis: Port 10300 ist rohes TCP und wird nicht ueber einen normalen HTTP-Traefik-Router gefuehrt. Entweder den Port im internen LAN direkt freigeben oder einen expliziten Traefik-TCP-Router verwenden. Nicht ins Internet exponieren.

## Streaming
Der Dienst meldet `supports_transcript_streaming=true` und sendet:
- `transcript-start`
- `transcript-chunk` fuer neu festgeschriebenen Text
- `transcript-stop`
- anschliessend immer `transcript` mit dem vollstaendigen finalen Ergebnis

Nur der von cohear als `final` markierte, unveraenderliche Anteil wird als `transcript-chunk` ausgesendet. `stable` und `tentative` werden nicht als committed Wyoming-Text ausgegeben, damit bereits angezeigte Woerter nicht spaeter korrigiert werden muessen.

## VAD/Endpointing
Silero VAD laeuft serverseitig. Ausgangswerte:
- `VAD_START_THRESHOLD=0.50`
- `VAD_END_THRESHOLD=0.35`
- `VAD_MIN_SPEECH_MS=160`
- `VAD_ENDPOINT_SILENCE_MS=700`
- `VAD_MIN_UTTERANCE_MS=1000`

Zu fruehes Abschneiden: `VAD_ENDPOINT_SILENCE_MS` auf 900-1200 erhoehen.
Zu viele Starts durch Geraeusche: `VAD_START_THRESHOLD` auf etwa 0.60 erhoehen.

## Firewall
Nur Home Assistant bzw. das interne Voice-Netz sollte TCP/10300 des RZ erreichen koennen. Das cohear-Backend selbst wird nicht publiziert.

## Diagnose
RZ:
`docker compose logs -f wyoming cohear-engine`

Porttest von einem Rechner im HA-Netz:
`nc -vz rz.home.arpa 10300`

Wenn HA den Dienst sieht, aber keine Transkription kommt, zuerst Audioformat-/VAD-Meldungen im `wyoming`-Log und danach Streamfehler im `cohear-engine`-Log pruefen.
