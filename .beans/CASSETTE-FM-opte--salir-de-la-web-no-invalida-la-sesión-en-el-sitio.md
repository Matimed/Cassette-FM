---
# CASSETTE-FM-opte
title: Salir de la web no invalida la sesión en el sitio
status: todo
type: bug
created_at: 2026-12-10T23:41:37Z
updated_at: 2026-12-10T23:41:37Z
---

Visto en la prueba real del 10/12/2026: `POST /api/salir` (relay/cassette_relay/api.py `salir`) solo borra la cookie del
navegador; la sesión es una cookie firmada de 180 días (`DURACION_SESION`) y sigue valiendo si alguien la copió antes. La única
revocación es «Cerrar sesiones», que corta todas las de la cuenta. Viene de f65d036 (19/11). Ver si conviene revocar esa
sesión sola al salir (p. ej. una lista de sesiones cerradas hasta que vencen).
