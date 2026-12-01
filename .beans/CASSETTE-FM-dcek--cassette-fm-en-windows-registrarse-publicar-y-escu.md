---
# CASSETTE-FM-dcek
title: 'cassette-fm en Windows: registrarse, publicar y escuchar desde la web'
status: draft
type: feature
priority: deferred
created_at: 2026-12-01T01:09:05Z
updated_at: 2026-12-01T01:09:05Z
parent: CASSETTE-FM-5wge
---

Que un amigo con Windows pueda usar la plataforma social (CASSETTE-FM-k960) **desde la web**: registrarse, publicar sus emisoras de
Spotify y escuchar las de otros. Sin escucha local ni interfaz de escritorio al principio (eso sería un segundo paso: algo como el
applet, por ejemplo un ícono en la bandeja que le hable a la API en `127.0.0.1:7710`). **Diferida al final** a pedido del usuario:
si antes se hace el enfoque B de la plataforma (reproducir en el navegador con el Web Playback SDK), Windows solo necesitaría publicar.

Qué hace falta en la PC para cada cosa:
- Registrarse (`cassette setup`): Python y HTTP; fácil.
- Publicar: Web API de Spotify + puente; sin audio, pero hoy el puente exige el bus (ver CASSETTE-FM-qnx8, "puente sin audio").
- Escuchar emisoras ajenas desde la web (enfoque A): la PC es receptor → Soloist + bus + MP3 hacia el sitio. Es lo difícil.

Opciones analizadas el 30/11/2026:
1. **Contenedor Linux: WSL2 (recomendada) o Docker.** Corre lo mismo que hoy (Soloist de Linux con `--pipewire-device`, PipeWire
   propio con el sink virtual, GStreamer, puente); casi sin código. Docker en Windows corre sobre WSL2 igual y agrega una capa sin
   resolver nada, salvo que se quiera una imagen cerrada. Costo: instalar WSL2 (una VM de cientos de MB). **Incógnita:** si el
   emparejamiento de Soloist (Spotify Connect en la LAN) atraviesa la red: con Docker Desktop (NAT dentro de la VM) casi seguro que
   no; con WSL2 en red *mirrored* (Windows 11) podría. Primer paso: un spike descartable corriendo `instalar.sh` en Ubuntu de WSL con
   systemd y red mirrored, y ver si el celular encuentra a Soloist y si el sink virtual anda. Si anda: instalador PowerShell que prepare
   WSL y llame a `instalar.sh`.
2. **Nativo con adaptadores** (CASSETTE-FM-qnx8). Lo más cómodo para el usuario final y lo más trabajo. El bus en Windows no tiene
   salida limpia: Soloist no deja elegir dispositivo; se puede capturar solo su proceso (process loopback, Windows 10 2004+, sin
   driver) pero igual suena en los parlantes (verificar si bajando el volumen de su sesión con `ISimpleAudioVolume` la captura queda
   intacta); o VB-Cable como predeterminado, que afecta a todo el sistema.
3. **Windows solo publica y se escucha en el navegador** (enfoque B de k960). Elimina el problema del audio y le sirve a cualquiera sin
   instalar nada; es otro proyecto más grande (sintonía en JS; la agenda es pura y se porta; iOS corta con la pantalla bloqueada; voces
   del DJ en la página). Si no cruza el emparejamiento en WSL, es el plan B.

Ojo: registro y publicación viven en las ramas `cadenas-compartidas`/`escritorio-wayland`; arrancar desde ahí una vez unidas.
Fuentes: developer.spotify.com/documentation/soloist (overview, features, reference/command-line, downloads-and-updates).
