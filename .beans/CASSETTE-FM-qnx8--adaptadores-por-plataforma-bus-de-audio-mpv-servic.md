---
# CASSETTE-FM-qnx8
title: 'Adaptadores por plataforma: bus de audio, mpv, servicios y escritorio detrás de interfaces'
status: todo
type: task
created_at: 2026-12-01T01:09:05Z
updated_at: 2026-12-01T01:09:05Z
parent: CASSETTE-FM-5wge
---

Separar lo que depende del sistema detrás de interfaces chicas, con una implementación por plataforma elegida según la instalación
(patrón adapter), para que el núcleo (agenda, reproductores, puente, DJ) no llame a `pactl`, `systemctl` ni sockets Unix directamente.
Vale por sí mismo (más fácil probar y sumar escritorios, incluido Wayland), no solo como requisito de Windows/macOS. Idea del usuario, 30/11/2026.

Costuras propuestas (el código ya inyecta parte: `AudioRouter` recibe `pactl`, `LanStream` recibe el lanzador de GStreamer):

- **Bus de audio**: crear el bus, monitor local con volumen y mute, dirigir cada fuente (mpv, voz, Soloist) y dar la fuente de captura
  para el codificador. Linux: lo de hoy (`pactl` + `pulsesrc`). macOS: process tap de Core Audio (macOS 14.2+, `CATapDescription`
  con `muteBehavior` = `mutedWhenTapped`: captura a Soloist sin que suene en los parlantes; necesita un helper nativo o el paquete
  `catap` de PyPI y permiso de grabación) o BlackHole como plan B. Windows: sin solución limpia (ver la tarea de Windows).
- **Transporte de mpv**: socket Unix en Linux/macOS, named pipe en Windows; la API JSON IPC es la misma.
- **Gestor de servicios**: arrancar, parar y reiniciar la radio, Soloist y el DJ. systemd de usuario en Linux, launchd (LaunchAgents) en
  macOS, proceso supervisado o tarea al iniciar sesión en Windows. Lo usan `cli.py` (`stop/start`) y `recuperacion.py`.
- **Escritorio**: avisos, teclas multimedia (MPRIS en Linux, Now Playing en macOS) y atajos; implementación vacía donde no haya.
- **Puente sin audio**: que publicar la cadena (catálogo y agenda) y registrarse no exijan el bus; hoy `servicio.py` no arranca el
  puente sin `bus_audio`. Es lo primero que destraba un "modo solo publicar" en cualquier sistema.

Hacerlo de a poco, empezando por el gestor de servicios y el escritorio, con TDD y sin cambiar el comportamiento en Linux.
Conviene arrancar después de unir `escritorio-wayland` a `main`, que toca mucho `servicio.py`.
