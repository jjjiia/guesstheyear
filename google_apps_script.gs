/** @OnlyCurrentDoc */

/**
 * Guess the Year -> Google Sheet
 *
 * @OnlyCurrentDoc (above) limits access to this one spreadsheet only.
 *
 * Paste into the sheet: Extensions -> Apps Script, replace everything, save.
 * Deploy -> New deployment -> type "Web app"; Execute as: Me; Who has access: Anyone.
 * Copy the /exec URL into SHEET_URL in index.html.
 * After editing this code: Deploy -> Manage deployments -> Edit -> Version: New version.
 *
 * The sheet needs a header row containing "wikidata_id" and "score" columns.
 * score is blank = never played; otherwise the points from the latest play (0-3).
 * "date answered" gets the time of the latest play; the column is added if missing.
 */

const SHEET_NAME = ''; // tab name; leave '' to use the first tab

function getSheet_() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  return SHEET_NAME ? ss.getSheetByName(SHEET_NAME) : ss.getSheets()[0];
}

function columns_(sheet) {
  const header = sheet.getRange(1, 1, 1, sheet.getLastColumn()).getValues()[0]
    .map(h => String(h).trim().toLowerCase());
  const id = header.indexOf('wikidata_id') + 1;
  const score = header.indexOf('score') + 1;
  if (!id || !score) throw new Error('Header row needs "wikidata_id" and "score" columns');
  let answered = header.indexOf('date answered') + 1;
  if (!answered) {
    answered = header.length + 1;
    sheet.getRange(1, answered).setValue('date answered');
  }
  return { id, score, answered };
}

function json_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

// GET -> { total, played, ids }: sum of the score column, number of movies played,
// and the wikidata_ids of played movies.
function doGet() {
  const sheet = getSheet_();
  const cols = columns_(sheet);
  const last = sheet.getLastRow();
  let total = 0;
  const ids = [];
  if (last > 1) {
    const idVals = sheet.getRange(2, cols.id, last - 1, 1).getValues();
    sheet.getRange(2, cols.score, last - 1, 1).getValues().forEach(([v], i) => {
      if (v !== '' && v !== null) { ids.push(String(idVals[i][0])); total += Number(v) || 0; }
    });
  }
  return json_({ ok: true, total, played: ids.length, ids });
}

// POST body (JSON, sent as text/plain): { wikidata_id, points }
function doPost(e) {
  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    const data = JSON.parse(e.postData.contents);
    const points = Number(data.points);
    if (!/^Q\d+$/.test(data.wikidata_id) || ![0, 1, 2, 3].includes(points)) {
      return json_({ ok: false, error: 'bad input' });
    }
    const sheet = getSheet_();
    const cols = columns_(sheet);
    const cell = sheet.getRange(2, cols.id, Math.max(sheet.getLastRow() - 1, 1), 1)
      .createTextFinder(data.wikidata_id).matchEntireCell(true).findNext();
    if (!cell) return json_({ ok: false, error: 'movie not found' });
    sheet.getRange(cell.getRow(), cols.score).setValue(points);
    sheet.getRange(cell.getRow(), cols.answered).setValue(new Date()).setNumberFormat('yyyy-mm-dd hh:mm:ss');
    return json_({ ok: true, row: cell.getRow() });
  } finally {
    lock.releaseLock();
  }
}
