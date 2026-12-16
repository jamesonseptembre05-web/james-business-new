/**
 * JAMES BUSINESS — Google Drive daily backup
 *
 * Paste this file into Google Apps Script as Code.gs.
 * Before running setupDailyBackup(), set BACKUP_API_TOKEN in
 * Project Settings > Script properties. Never commit the token here.
 */

const BACKUP_ENDPOINT = "https://james-business-new.onrender.com/api/automatic-backup";
const BACKUP_FOLDER_NAME = "JAMES BUSINESS BACKUPS";

function setupDailyBackup() {
  const token = PropertiesService.getScriptProperties().getProperty("BACKUP_API_TOKEN");
  if (!token || token.length < 32) {
    throw new Error("Add BACKUP_API_TOKEN in Project Settings > Script properties first.");
  }

  const folders = DriveApp.getFoldersByName(BACKUP_FOLDER_NAME);
  const folder = folders.hasNext() ? folders.next() : DriveApp.createFolder(BACKUP_FOLDER_NAME);
  PropertiesService.getScriptProperties().setProperty("BACKUP_FOLDER_ID", folder.getId());

  ScriptApp.getProjectTriggers().forEach(function(trigger) {
    if (trigger.getHandlerFunction() === "backupToDrive") {
      ScriptApp.deleteTrigger(trigger);
    }
  });

  ScriptApp.newTrigger("backupToDrive").timeBased().everyDays(1).atHour(2).create();
  backupToDrive();
}

function backupToDrive() {
  const props = PropertiesService.getScriptProperties();
  const token = props.getProperty("BACKUP_API_TOKEN");
  const folderId = props.getProperty("BACKUP_FOLDER_ID");

  if (!token || token.length < 32) throw new Error("BACKUP_API_TOKEN is missing or invalid.");
  if (!folderId) throw new Error("Run setupDailyBackup() first.");

  const response = UrlFetchApp.fetch(BACKUP_ENDPOINT, {
    method: "get",
    headers: { Authorization: "Bearer " + token },
    muteHttpExceptions: true
  });

  const status = response.getResponseCode();
  if (status !== 200) {
    throw new Error("Backup failed. HTTP " + status + ": " + response.getContentText().slice(0, 300));
  }

  const timestamp = Utilities.formatDate(new Date(), "UTC", "yyyy-MM-dd_HH-mm-ss");
  const blob = response.getBlob().setName("JAMES_BUSINESS_BACKUP_" + timestamp + ".zip");
  DriveApp.getFolderById(folderId).createFile(blob);
}
