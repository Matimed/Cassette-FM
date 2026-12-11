// Mutear al locutor: la casilla del menú. Lógica sin DOM (la página la importa y se prueba con `node --test`).

const radioDe = (estado) => (estado && estado.receptor && estado.receptor.radio) || null;

// Solo la cuenta (un invitado nunca ve la casilla, ni con control) y con una radio en línea de la que leer el estado.
export const puedeMutear = (estado) =>
  !!(estado && !estado.invitado && estado.receptor && estado.receptor.en_linea && radioDe(estado));

// Lo que dice la PC: solo `true` es muteado.
export const locutorMuteado = (estado) => {
  const radio = radioDe(estado);
  return !!radio && radio.locutor_muteado === true;
};

export const cuerpoLocutor = (muteado) => ({ muteado: muteado === true });
