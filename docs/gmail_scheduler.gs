/**
 * GEMMA-OS · Programador de envíos de Gmail (Google Apps Script).
 *
 * Cómo desplegarlo (una sola vez):
 *  1. Entra a https://script.google.com con la cuenta de Gmail que enviará los correos y crea un proyecto nuevo.
 *  2. Pega todo este archivo en Code.gs.
 *  3. Menú "Configuración del proyecto" > "Propiedades de la secuencia de comandos" > agrega:
 *       TOKEN = (una clave larga y secreta que inventes; la usará GEMMA-OS)
 *  4. "Implementar" > "Nueva implementación" > tipo "Aplicación web":
 *       Ejecutar como: Yo   |   Quién tiene acceso: Cualquier usuario
 *     Autoriza los permisos solicitados (Gmail y activadores).
 *  5. Copia la URL de la aplicación web y, junto con el TOKEN, guárdalas en el archivo local de cuentas de
 *     GEMMA-OS (campos apps_script_url y apps_script_token de la cuenta "gmail"). Nunca los subas a Git.
 *
 * Límite de Google: cuentas gratuitas permiten ~20 activadores simultáneos por script, es decir,
 * ~20 correos programados pendientes a la vez.
 */

var PREFIJO = 'prog_';

function doPost(e) {
  try {
    var d = JSON.parse(e.postData.contents);
    var token = PropertiesService.getScriptProperties().getProperty('TOKEN');
    if (!token || d.token !== token) return salida({ ok: false, error: 'no autorizado' });
    if (d.action === 'schedule') return salida(programar(d.draftId, d.sendAt));
    if (d.action === 'cancel') return salida(cancelar(d.draftId, d.triggerId));
    return salida({ ok: false, error: 'acción desconocida' });
  } catch (err) {
    return salida({ ok: false, error: String(err) });
  }
}

function salida(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

function programar(draftId, sendAt) {
  if (!draftId || !sendAt) return { ok: false, error: 'faltan datos' };
  var fecha = new Date(sendAt);
  if (isNaN(fecha.getTime())) return { ok: false, error: 'fecha inválida' };
  GmailApp.getDraft(draftId); // lanza error si el borrador no existe
  var trigger = ScriptApp.newTrigger('enviarVencidos').timeBased().at(fecha).create();
  PropertiesService.getScriptProperties().setProperty(
    PREFIJO + draftId,
    JSON.stringify({ sendAt: fecha.getTime(), triggerId: trigger.getUniqueId() })
  );
  return { ok: true, triggerId: trigger.getUniqueId() };
}

function cancelar(draftId, triggerId) {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getUniqueId() === triggerId) ScriptApp.deleteTrigger(t);
  });
  PropertiesService.getScriptProperties().deleteProperty(PREFIJO + draftId);
  return { ok: true };
}

/** Se ejecuta en la nube de Google cuando vence un activador: envía todos los borradores vencidos. */
function enviarVencidos() {
  var props = PropertiesService.getScriptProperties();
  var todo = props.getProperties();
  var ahora = Date.now();
  Object.keys(todo).forEach(function (k) {
    if (k.indexOf(PREFIJO) !== 0) return;
    var info = JSON.parse(todo[k]);
    if (info.sendAt > ahora + 60000) return;
    try {
      GmailApp.getDraft(k.substring(PREFIJO.length)).send();
    } catch (err) {
      console.error('No se pudo enviar ' + k + ': ' + err); // p. ej. borrador cancelado o eliminado
    }
    props.deleteProperty(k);
    ScriptApp.getProjectTriggers().forEach(function (t) {
      if (t.getUniqueId() === info.triggerId) ScriptApp.deleteTrigger(t);
    });
  });
}
