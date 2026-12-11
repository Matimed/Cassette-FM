import test from "node:test";
import assert from "node:assert/strict";
import { puedeMutear, locutorMuteado, cuerpoLocutor } from "../locutor.js";

const cuenta = (radio, en_linea = true) => ({ usuario: "ana", receptor: { pc: 1, en_linea, radio } });

test("la casilla es solo de la cuenta con una radio en línea", () => {
  assert.equal(puedeMutear(cuenta({ encendida: true })), true);
  assert.equal(puedeMutear(cuenta({ encendida: false })), true);          // apagada igual se puede dejar elegido
  assert.equal(puedeMutear(cuenta({ encendida: true }, false)), false);   // la PC no está conectada
  assert.equal(puedeMutear(cuenta(null)), false);                         // todavía sin estado de la radio
  assert.equal(puedeMutear({ usuario: "ana", receptor: null }), false);
  assert.equal(puedeMutear(null), false);
  assert.equal(puedeMutear(undefined), false);
});

test("un invitado nunca puede mutear, con o sin control", () => {
  for (const control of [false, true]) {
    const estado = { invitado: { nombre: "Asado", control }, receptor: { pc: 1, en_linea: true, radio: { encendida: true } } };
    assert.equal(puedeMutear(estado), false);
  }
});

test("locutorMuteado lee lo que dice la PC y solo true cuenta", () => {
  assert.equal(locutorMuteado(cuenta({ locutor_muteado: true })), true);
  assert.equal(locutorMuteado(cuenta({ locutor_muteado: false })), false);
  assert.equal(locutorMuteado(cuenta({})), false);                        // una PC vieja no lo manda
  assert.equal(locutorMuteado(cuenta({ locutor_muteado: "si" })), false);
  assert.equal(locutorMuteado(cuenta(null)), false);
  assert.equal(locutorMuteado(null), false);
});

test("el cuerpo del pedido es un booleano de verdad", () => {
  assert.deepEqual(cuerpoLocutor(true), { muteado: true });
  assert.deepEqual(cuerpoLocutor(false), { muteado: false });
  assert.deepEqual(cuerpoLocutor(undefined), { muteado: false });
});
