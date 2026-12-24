# -*- coding: utf-8 -*-
"""Патч для AyuGram: чаты, удалённые собеседником, остаются в списке чатов.

Положите этот файл в корень репозитория вместо старого и запустите workflow
"AyuGram Windows": он сам вызывает этот скрипт перед сборкой.

Что меняется в исходниках:
  * личные сообщения сохраняются, пока они ещё есть, в том числе непрочитанные;
  * чат, удалённый собеседником, остаётся в списке после перезапуска;
  * удалённые сообщения видны в самом чате и подгружаются страницами;
  * при запуске ничего тяжёлого не делается, окно не зависает.

Скрипт можно запускать повторно: второй запуск ничего не меняет.
"""
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent


def fail(text):
    sys.exit("keep_deleted_chats.py: " + text)


NEW_FILES = {
"Telegram/SourceFiles/ayu/data/message_cache.h": r'''// This is the source code of AyuGram for Desktop.
//
// We do not and cannot prevent the use of our code,
// but be respectful and credit the original author.
//
// Copyright @Radolyn, 2026
#pragma once

#include "ayu/data/entities.h"

#include <string>
#include <vector>

// Plain SQLite storage behind the "keep deleted chats" feature.
//
// Every private message is copied here as soon as it is seen. When it gets
// deleted by the other side its row moves to the DeletedMessage table, the
// one that already feeds the chats and the "deleted messages" view.
//
// Nothing here depends on the application state, all calls are thread safe.
namespace AyuMessageCache {

struct KeptPeer {
	ID dialogId = 0;
	ID accessHash = 0;
	std::string firstName;
	std::string lastName;
	std::string username;
};

struct KeptChat {
	KeptPeer peer;
	int lastDeletedId = 0; // Newest message known as deleted, 0 if none.
	int lastCachedId = 0; // Newest message saved just in case, 0 if none.
	int syncedTill = 0; // Everything up to this id was already saved.
};

struct MediaFiles {
	std::string mediaPath;
	std::string hqThumbPath;
};

// Copies rows left by the previous version of the feature, a few at a time.
// Returns false when there is nothing left to do.
bool migrateOldRows(int limit);

void saveMessages(const std::vector<DeletedMessage> &messages);
void savePeers(ID userId, const std::vector<KeptPeer> &peers);
void saveSyncedTill(ID userId, ID dialogId, int messageId);
void saveMedia(
	ID userId,
	ID dialogId,
	int messageId,
	const MediaFiles &files);

[[nodiscard]] std::vector<KeptChat> chats(ID userId);

// All these return the dialogs that have got new deleted messages.
std::vector<ID> markDeleted(ID userId, const std::vector<int> &messageIds);
bool markDialogDeleted(ID userId, ID dialogId);

// Returns true if the message is completely saved and nothing is left to do.
bool markDeletedIfSaved(ID userId, ID dialogId, int messageId);

// Ids of saved messages between minId and maxId, maxId == 0 means no limit.
[[nodiscard]] std::vector<int> savedIds(
	ID userId,
	ID dialogId,
	int minId,
	int maxId);

// Deleted messages between minId and maxId (both included, 0 - no limit),
// at most 'limit' of them counting from the newest or from the oldest one.
// The result is always sorted from the newest to the oldest.
[[nodiscard]] std::vector<DeletedMessage> deletedSlice(
	ID userId,
	ID dialogId,
	int minId,
	int maxId,
	int limit,
	bool fromNewest);

// The user's own deletions, these messages should never come back.
std::vector<MediaFiles> forgetMessages(
	ID userId,
	const std::vector<int> &messageIds);
std::vector<MediaFiles> forgetPeriod(
	ID userId,
	ID dialogId,
	int minDate,
	int maxDate);
std::vector<MediaFiles> forgetDialog(ID userId, ID dialogId);

} // namespace AyuMessageCache
''',

"Telegram/SourceFiles/ayu/data/message_cache.cpp": r'''// This is the source code of AyuGram for Desktop.
//
// We do not and cannot prevent the use of our code,
// but be respectful and credit the original author.
//
// Copyright @Radolyn, 2026
#include "ayu/data/message_cache.h"

#include "ayu/libs/sqlite/sqlite3.h"
#include "base/unixtime.h"

#include <algorithm>
#include <mutex>
#include <set>

namespace AyuDatabase {

// Defined in ayu_database.cpp, guards the same database file.
std::recursive_mutex &Mutex();

} // namespace AyuDatabase

namespace AyuMessageCache {
namespace {

// The previous version kept its copies in the DeletedMessage table
// under a fake user id with this bit set.
constexpr auto kOldCacheFlag = ID(1) << 62;

constexpr auto kSchema = R"(
CREATE TABLE IF NOT EXISTS AyuMessageCache (
	userId INTEGER NOT NULL,
	messageId INTEGER NOT NULL,
	dialogId INTEGER NOT NULL,
	groupedId INTEGER NOT NULL,
	fromId INTEGER NOT NULL,
	date INTEGER NOT NULL,
	flags INTEGER NOT NULL,
	editDate INTEGER NOT NULL,
	views INTEGER NOT NULL,
	text TEXT NOT NULL,
	textEntities BLOB NOT NULL,
	mediaPath TEXT NOT NULL,
	hqThumbPath TEXT NOT NULL,
	documentType INTEGER NOT NULL,
	documentSerialized BLOB NOT NULL,
	mimeType TEXT NOT NULL,
	PRIMARY KEY (userId, messageId)
);
CREATE INDEX IF NOT EXISTS idx_ayu_message_cache_dialog
	ON AyuMessageCache (userId, dialogId, messageId);
CREATE TABLE IF NOT EXISTS AyuKeptPeer (
	userId INTEGER NOT NULL,
	dialogId INTEGER NOT NULL,
	accessHash INTEGER NOT NULL DEFAULT 0,
	firstName TEXT NOT NULL DEFAULT '',
	lastName TEXT NOT NULL DEFAULT '',
	username TEXT NOT NULL DEFAULT '',
	syncedTill INTEGER NOT NULL DEFAULT 0,
	PRIMARY KEY (userId, dialogId)
);
)";

// Moves rows of AyuMessageCache aliased as "c" to the DeletedMessage table.
// Messages without an edit date must have it equal to the creation date,
// otherwise they are displayed as edited.
constexpr auto kMoveToDeleted = R"(
INSERT INTO DeletedMessage (
	userId, dialogId, groupedId, peerId, fromId, topicId, messageId, date,
	flags, editDate, views, fwdFlags, fwdFromId, fwdName, fwdDate,
	fwdPostAuthor, replyFlags, replyMessageId, replyPeerId, replyTopId,
	replyForumTopic, replySerialized, entityCreateDate, text, textEntities,
	mediaPath, hqThumbPath, documentType, documentSerialized,
	thumbsSerialized, documentAttributesSerialized, mimeType)
SELECT
	c.userId, c.dialogId, c.groupedId, c.dialogId, c.fromId, 0, c.messageId,
	c.date, c.flags, CASE WHEN c.editDate = 0 THEN ?1 ELSE c.editDate END,
	c.views, 0, 0, '', 0, '', 0, 0, 0, 0, 0, X'', ?1, c.text, c.textEntities,
	c.mediaPath, c.hqThumbPath, c.documentType, c.documentSerialized,
	X'', X'', c.mimeType
FROM AyuMessageCache AS c
WHERE c.userId = ?2 AND %1 AND NOT EXISTS (
	SELECT 1 FROM DeletedMessage AS d
	WHERE d.userId = c.userId
		AND d.dialogId = c.dialogId
		AND d.topicId = 0
		AND d.messageId = c.messageId))";

class Statement final {
public:
	Statement(sqlite3 *db, const std::string &sql) : _db(db) {
		if (!db) {
			return;
		}
		if (sqlite3_prepare_v2(db, sql.c_str(), -1, &_stmt, nullptr)
			!= SQLITE_OK) {
			LOG(("Message Cache Error: prepare, %1"
				).arg(QString::fromUtf8(sqlite3_errmsg(db))));
			_stmt = nullptr;
		}
	}
	Statement(const Statement &other) = delete;
	Statement &operator=(const Statement &other) = delete;
	~Statement() {
		sqlite3_finalize(_stmt);
	}

	Statement &bind(int index, ID value) {
		if (_stmt) {
			sqlite3_bind_int64(_stmt, index, value);
		}
		return *this;
	}
	Statement &bind(int index, const std::string &value) {
		if (_stmt) {
			sqlite3_bind_text(
				_stmt,
				index,
				value.data(),
				int(value.size()),
				SQLITE_TRANSIENT);
		}
		return *this;
	}
	Statement &bind(int index, const std::vector<char> &value) {
		if (_stmt) {
			// An empty vector must become an empty blob, not a NULL.
			sqlite3_bind_blob(
				_stmt,
				index,
				value.empty() ? "" : value.data(),
				int(value.size()),
				SQLITE_TRANSIENT);
		}
		return *this;
	}

	// Moves to the next row, false if there are no more rows.
	[[nodiscard]] bool next() {
		if (!_stmt) {
			return false;
		}
		const auto code = sqlite3_step(_stmt);
		if (code != SQLITE_ROW && code != SQLITE_DONE) {
			LOG(("Message Cache Error: step, %1"
				).arg(QString::fromUtf8(sqlite3_errmsg(_db))));
		}
		return (code == SQLITE_ROW);
	}
	// Runs the statement to the end, returns true on success.
	bool run() {
		if (!_stmt) {
			return false;
		}
		auto code = sqlite3_step(_stmt);
		while (code == SQLITE_ROW) {
			code = sqlite3_step(_stmt);
		}
		const auto result = (code == SQLITE_DONE);
		if (!result) {
			LOG(("Message Cache Error: run, %1"
				).arg(QString::fromUtf8(sqlite3_errmsg(_db))));
		}
		sqlite3_reset(_stmt);
		return result;
	}
	void reset() {
		if (_stmt) {
			sqlite3_reset(_stmt);
		}
	}

	[[nodiscard]] ID number(int column) const {
		return sqlite3_column_int64(_stmt, column);
	}
	[[nodiscard]] std::string text(int column) const {
		const auto data = reinterpret_cast<const char*>(
			sqlite3_column_text(_stmt, column));
		return data
			? std::string(data, sqlite3_column_bytes(_stmt, column))
			: std::string();
	}
	[[nodiscard]] std::vector<char> blob(int column) const {
		const auto data = static_cast<const char*>(
			sqlite3_column_blob(_stmt, column));
		return data
			? std::vector<char>(
				data,
				data + sqlite3_column_bytes(_stmt, column))
			: std::vector<char>();
	}

private:
	sqlite3 *_db = nullptr;
	sqlite3_stmt *_stmt = nullptr;

};

void Execute(sqlite3 *db, const char *sql) {
	auto error = (char*)nullptr;
	if (sqlite3_exec(db, sql, nullptr, nullptr, &error) != SQLITE_OK) {
		LOG(("Message Cache Error: execute, %1"
			).arg(QString::fromUtf8(error ? error : "unknown")));
	}
	sqlite3_free(error);
}

// Must be called and used only with the mutex locked.
[[nodiscard]] sqlite3 *Connection() {
	static const auto result = []() -> sqlite3* {
		auto db = (sqlite3*)nullptr;
		if (sqlite3_open("./tdata/ayudata.db", &db) != SQLITE_OK) {
			LOG(("Message Cache Error: could not open the database."));
			sqlite3_close(db);
			return nullptr;
		}
		sqlite3_busy_timeout(db, 5000);
		Execute(db, "PRAGMA journal_mode = WAL");
		Execute(db, "PRAGMA synchronous = 1");
		Execute(db, kSchema);
		return db;
	}();
	return result;
}

class Transaction final {
public:
	explicit Transaction(sqlite3 *db) : _db(db) {
		if (_db) {
			Execute(_db, "BEGIN IMMEDIATE");
		}
	}
	Transaction(const Transaction &other) = delete;
	Transaction &operator=(const Transaction &other) = delete;
	~Transaction() {
		if (_db) {
			Execute(_db, "COMMIT");
		}
	}

private:
	sqlite3 *_db = nullptr;

};

[[nodiscard]] std::string MoveToDeletedSql(const std::string &condition) {
	auto result = std::string(kMoveToDeleted);
	const auto position = result.find("%1");
	return result.replace(position, 2, condition);
}

[[nodiscard]] bool HasMissingMedia(
		int documentType,
		const std::string &mediaPath) {
	return documentType && (mediaPath.empty() || mediaPath == "/");
}

[[nodiscard]] std::vector<MediaFiles> Forget(
		sqlite3 *db,
		const std::string &condition,
		const std::vector<ID> &values) {
	auto result = std::vector<MediaFiles>();
	for (const auto &table : { "AyuMessageCache", "DeletedMessage" }) {
		const auto tail = std::string(" FROM ")
			+ table
			+ " WHERE "
			+ condition;
		auto select = Statement(db, "SELECT mediaPath, hqThumbPath"
			+ tail
			+ " AND (length(mediaPath) > 1 OR length(hqThumbPath) > 1)");
		auto remove = Statement(db, "DELETE" + tail);
		for (auto i = 0; i != int(values.size()); ++i) {
			select.bind(i + 1, values[i]);
			remove.bind(i + 1, values[i]);
		}
		while (select.next()) {
			result.push_back({ select.text(0), select.text(1) });
		}
		select.reset();
		remove.run();
	}
	return result;
}

} // namespace

bool migrateOldRows(int limit) {
	const auto lock = std::scoped_lock(AyuDatabase::Mutex());
	const auto db = Connection();
	if (!db) {
		return false;
	}
	auto till = ID(0);
	{
		auto statement = Statement(db, R"(
			SELECT max(fakeId) FROM (
				SELECT fakeId FROM DeletedMessage
				WHERE userId >= ?1 ORDER BY userId LIMIT ?2))");
		statement.bind(1, kOldCacheFlag).bind(2, limit);
		if (!statement.next() || !(till = statement.number(0))) {
			return false;
		}
	}
	const auto transaction = Transaction(db);
	// The same rows in both statements, "ORDER BY userId" uses an index.
	const auto rows = std::string(R"( fakeId IN (
		SELECT fakeId FROM DeletedMessage
		WHERE userId >= ?1 ORDER BY userId LIMIT ?2))");
	const auto copied = Statement(db, R"(
		INSERT OR IGNORE INTO AyuMessageCache (
			userId, messageId, dialogId, groupedId, fromId, date, flags,
			editDate, views, text, textEntities, mediaPath, hqThumbPath,
			documentType, documentSerialized, mimeType)
		SELECT
			userId - ?1, messageId, dialogId, groupedId, fromId, date, flags,
			CASE
				WHEN abs(editDate - entityCreateDate) < 3 THEN 0
				ELSE editDate
			END, views, text, textEntities, mediaPath, hqThumbPath,
			documentType, documentSerialized, mimeType
		FROM DeletedMessage WHERE dialogId > 0 AND)" + rows
	).bind(1, kOldCacheFlag).bind(2, limit).run();
	if (!copied) {
		return false;
	}
	return Statement(
		db,
		"DELETE FROM DeletedMessage WHERE" + rows
	).bind(1, kOldCacheFlag).bind(2, limit).run();
}

void saveMessages(const std::vector<DeletedMessage> &messages) {
	if (messages.empty()) {
		return;
	}
	const auto lock = std::scoped_lock(AyuDatabase::Mutex());
	const auto db = Connection();
	if (!db) {
		return;
	}
	const auto transaction = Transaction(db);
	auto deleted = Statement(db, R"(
		SELECT 1 FROM DeletedMessage
		WHERE userId = ?1 AND dialogId = ?2 AND topicId = 0
			AND messageId = ?3)");
	// Files that were saved already are kept when the text gets edited.
	auto save = Statement(db, R"(
		INSERT INTO AyuMessageCache (
			userId, messageId, dialogId, groupedId, fromId, date, flags,
			editDate, views, text, textEntities, mediaPath, hqThumbPath,
			documentType, documentSerialized, mimeType)
		VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14,
			?15, ?16)
		ON CONFLICT (userId, messageId) DO UPDATE SET
			flags = excluded.flags,
			editDate = excluded.editDate,
			views = excluded.views,
			text = excluded.text,
			textEntities = excluded.textEntities,
			mediaPath = CASE
				WHEN excluded.documentType = documentType
					AND excluded.mimeType = mimeType
				THEN mediaPath
				ELSE excluded.mediaPath
			END,
			hqThumbPath = CASE
				WHEN excluded.documentType = documentType
					AND excluded.mimeType = mimeType
				THEN hqThumbPath
				ELSE excluded.hqThumbPath
			END,
			documentType = excluded.documentType,
			documentSerialized = excluded.documentSerialized,
			mimeType = excluded.mimeType)");
	for (const auto &message : messages) {
		const auto known = deleted.bind(
			1,
			message.userId
		).bind(
			2,
			message.dialogId
		).bind(
			3,
			message.messageId
		).next();
		deleted.reset();
		if (known) {
			continue;
		}
		save.bind(1, message.userId
		).bind(2, message.messageId
		).bind(3, message.dialogId
		).bind(4, message.groupedId
		).bind(5, message.fromId
		).bind(6, message.date
		).bind(7, message.flags
		).bind(8, message.editDate
		).bind(9, message.views
		).bind(10, message.text
		).bind(11, message.textEntities
		).bind(12, message.mediaPath
		).bind(13, message.hqThumbPath
		).bind(14, message.documentType
		).bind(15, message.documentSerialized
		).bind(16, message.mimeType
		).run();
	}
}

void savePeers(ID userId, const std::vector<KeptPeer> &peers) {
	if (peers.empty()) {
		return;
	}
	const auto lock = std::scoped_lock(AyuDatabase::Mutex());
	const auto db = Connection();
	if (!db) {
		return;
	}
	const auto transaction = Transaction(db);
	auto save = Statement(db, R"(
		INSERT INTO AyuKeptPeer (
			userId, dialogId, accessHash, firstName, lastName, username)
		VALUES (?1, ?2, ?3, ?4, ?5, ?6)
		ON CONFLICT (userId, dialogId) DO UPDATE SET
			accessHash = excluded.accessHash,
			firstName = excluded.firstName,
			lastName = excluded.lastName,
			username = excluded.username)");
	for (const auto &peer : peers) {
		save.bind(1, userId
		).bind(2, peer.dialogId
		).bind(3, peer.accessHash
		).bind(4, peer.firstName
		).bind(5, peer.lastName
		).bind(6, peer.username
		).run();
	}
}

void saveSyncedTill(ID userId, ID dialogId, int messageId) {
	const auto lock = std::scoped_lock(AyuDatabase::Mutex());
	const auto db = Connection();
	Statement(db, R"(
		INSERT INTO AyuKeptPeer (userId, dialogId, syncedTill)
		VALUES (?1, ?2, ?3)
		ON CONFLICT (userId, dialogId) DO UPDATE SET
			syncedTill = max(syncedTill, excluded.syncedTill))"
	).bind(1, userId).bind(2, dialogId).bind(3, messageId).run();
}

void saveMedia(
		ID userId,
		ID dialogId,
		int messageId,
		const MediaFiles &files) {
	const auto lock = std::scoped_lock(AyuDatabase::Mutex());
	const auto db = Connection();
	if (!db) {
		return;
	}
	const auto transaction = Transaction(db);
	// The message could be deleted while its media was still loading.
	for (const auto &table : { "AyuMessageCache", "DeletedMessage" }) {
		Statement(db, std::string("UPDATE ") + table + R"( SET
				mediaPath = ?1,
				hqThumbPath = CASE WHEN ?2 = '' THEN hqThumbPath ELSE ?2 END
			WHERE userId = ?3 AND dialogId = ?4 AND messageId = ?5
				AND length(mediaPath) < 2)"
		).bind(1, files.mediaPath
		).bind(2, files.hqThumbPath
		).bind(3, userId
		).bind(4, dialogId
		).bind(5, messageId
		).run();
	}
}

std::vector<KeptChat> chats(ID userId) {
	const auto lock = std::scoped_lock(AyuDatabase::Mutex());
	auto result = std::vector<KeptChat>();
	const auto db = Connection();
	auto statement = Statement(db, R"(
		SELECT ids.dialogId, max(ids.deleted), max(ids.cached),
			coalesce(p.accessHash, 0), coalesce(p.firstName, ''),
			coalesce(p.lastName, ''), coalesce(p.username, ''),
			coalesce(p.syncedTill, 0)
		FROM (
			SELECT dialogId, max(messageId) AS deleted, 0 AS cached
			FROM DeletedMessage WHERE userId = ?1 AND dialogId > 0
			GROUP BY dialogId
			UNION ALL
			SELECT dialogId, 0, max(messageId)
			FROM AyuMessageCache WHERE userId = ?1
			GROUP BY dialogId
		) AS ids
		LEFT JOIN AyuKeptPeer AS p
			ON p.userId = ?1 AND p.dialogId = ids.dialogId
		GROUP BY ids.dialogId)");
	statement.bind(1, userId);
	while (statement.next()) {
		result.push_back({
			.peer = {
				.dialogId = statement.number(0),
				.accessHash = statement.number(3),
				.firstName = statement.text(4),
				.lastName = statement.text(5),
				.username = statement.text(6),
			},
			.lastDeletedId = int(statement.number(1)),
			.lastCachedId = int(statement.number(2)),
			.syncedTill = int(statement.number(7)),
		});
	}
	return result;
}

std::vector<ID> markDeleted(ID userId, const std::vector<int> &messageIds) {
	const auto lock = std::scoped_lock(AyuDatabase::Mutex());
	const auto db = Connection();
	if (!db || messageIds.empty()) {
		return {};
	}
	const auto now = base::unixtime::now();
	const auto transaction = Transaction(db);
	auto dialogs = std::set<ID>();
	auto find = Statement(db, R"(
		SELECT dialogId FROM AyuMessageCache
		WHERE userId = ?1 AND messageId = ?2)");
	auto move = Statement(db, MoveToDeletedSql("c.messageId = ?3"));
	auto remove = Statement(db, R"(
		DELETE FROM AyuMessageCache WHERE userId = ?1 AND messageId = ?2)");
	for (const auto id : messageIds) {
		const auto found = find.bind(1, userId).bind(2, id).next();
		const auto dialogId = found ? find.number(0) : ID(0);
		find.reset();
		if (found && move.bind(1, now).bind(2, userId).bind(3, id).run()) {
			remove.bind(1, userId).bind(2, id).run();
			dialogs.emplace(dialogId);
		}
	}
	return { begin(dialogs), end(dialogs) };
}

bool markDialogDeleted(ID userId, ID dialogId) {
	const auto lock = std::scoped_lock(AyuDatabase::Mutex());
	const auto db = Connection();
	if (!db) {
		return false;
	}
	const auto transaction = Transaction(db);
	const auto moved = Statement(
		db,
		MoveToDeletedSql("c.dialogId = ?3")
	).bind(1, base::unixtime::now()).bind(2, userId).bind(3, dialogId).run();
	if (!moved) {
		return false;
	}
	Statement(db, R"(
		DELETE FROM AyuMessageCache WHERE userId = ?1 AND dialogId = ?2)"
	).bind(1, userId).bind(2, dialogId).run();
	return sqlite3_changes(db) > 0;
}

bool markDeletedIfSaved(ID userId, ID dialogId, int messageId) {
	const auto lock = std::scoped_lock(AyuDatabase::Mutex());
	const auto db = Connection();
	auto missingMedia = false;
	{
		auto find = Statement(db, R"(
			SELECT documentType, mediaPath FROM AyuMessageCache
			WHERE userId = ?1 AND messageId = ?2 AND dialogId = ?3)");
		if (!find.bind(1, userId).bind(2, messageId).bind(3, dialogId).next()) {
			return false;
		}
		missingMedia = HasMissingMedia(int(find.number(0)), find.text(1));
	}
	if (missingMedia) {
		// Let the regular code take the media from the loaded message.
		Statement(db, R"(
			DELETE FROM AyuMessageCache WHERE userId = ?1 AND messageId = ?2)"
		).bind(1, userId).bind(2, messageId).run();
		return false;
	}
	return !markDeleted(userId, { messageId }).empty();
}

std::vector<int> savedIds(ID userId, ID dialogId, int minId, int maxId) {
	const auto lock = std::scoped_lock(AyuDatabase::Mutex());
	auto result = std::vector<int>();
	auto statement = Statement(Connection(), R"(
		SELECT messageId FROM AyuMessageCache
		WHERE userId = ?1 AND dialogId = ?2
			AND messageId >= ?3 AND (messageId <= ?4 OR ?4 = 0))");
	statement.bind(1, userId).bind(2, dialogId).bind(3, minId).bind(4, maxId);
	while (statement.next()) {
		result.push_back(int(statement.number(0)));
	}
	return result;
}

std::vector<DeletedMessage> deletedSlice(
		ID userId,
		ID dialogId,
		int minId,
		int maxId,
		int limit,
		bool fromNewest) {
	const auto lock = std::scoped_lock(AyuDatabase::Mutex());
	auto result = std::vector<DeletedMessage>();
	auto statement = Statement(Connection(), std::string(R"(
		SELECT groupedId, peerId, fromId, topicId, messageId, date, flags,
			editDate, views, entityCreateDate, text, textEntities, mediaPath,
			hqThumbPath, documentType, documentSerialized, mimeType
		FROM DeletedMessage
		WHERE userId = ?1 AND dialogId = ?2
			AND messageId >= ?3 AND (messageId <= ?4 OR ?4 = 0)
		ORDER BY messageId )") + (fromNewest ? "DESC" : "ASC") + " LIMIT ?5");
	statement.bind(1, userId
	).bind(2, dialogId
	).bind(3, minId
	).bind(4, maxId
	).bind(5, limit);
	while (statement.next()) {
		auto message = DeletedMessage();
		message.userId = userId;
		message.dialogId = dialogId;
		message.groupedId = statement.number(0);
		message.peerId = statement.number(1);
		message.fromId = statement.number(2);
		message.topicId = statement.number(3);
		message.messageId = int(statement.number(4));
		message.date = int(statement.number(5));
		message.flags = int(statement.number(6));
		message.editDate = int(statement.number(7));
		message.views = int(statement.number(8));
		message.entityCreateDate = int(statement.number(9));
		message.text = statement.text(10);
		message.textEntities = statement.blob(11);
		message.mediaPath = statement.text(12);
		message.hqThumbPath = statement.text(13);
		message.documentType = int(statement.number(14));
		message.documentSerialized = statement.blob(15);
		message.mimeType = statement.text(16);
		result.push_back(std::move(message));
	}
	if (!fromNewest) {
		std::reverse(begin(result), end(result));
	}
	return result;
}

std::vector<MediaFiles> forgetMessages(
		ID userId,
		const std::vector<int> &messageIds) {
	const auto lock = std::scoped_lock(AyuDatabase::Mutex());
	const auto db = Connection();
	if (!db) {
		return {};
	}
	const auto transaction = Transaction(db);
	auto result = std::vector<MediaFiles>();
	auto find = Statement(db, R"(
		SELECT mediaPath, hqThumbPath FROM AyuMessageCache
		WHERE userId = ?1 AND messageId = ?2)");
	auto remove = Statement(db, R"(
		DELETE FROM AyuMessageCache WHERE userId = ?1 AND messageId = ?2)");
	for (const auto id : messageIds) {
		if (find.bind(1, userId).bind(2, id).next()) {
			result.push_back({ find.text(0), find.text(1) });
		}
		find.reset();
		remove.bind(1, userId).bind(2, id).run();
	}
	return result;
}

std::vector<MediaFiles> forgetPeriod(
		ID userId,
		ID dialogId,
		int minDate,
		int maxDate) {
	const auto lock = std::scoped_lock(AyuDatabase::Mutex());
	const auto db = Connection();
	if (!db) {
		return {};
	}
	const auto transaction = Transaction(db);
	return Forget(
		db,
		"userId = ?1 AND dialogId = ?2 AND date > ?3 AND date < ?4",
		{ userId, dialogId, minDate, maxDate });
}

std::vector<MediaFiles> forgetDialog(ID userId, ID dialogId) {
	const auto lock = std::scoped_lock(AyuDatabase::Mutex());
	const auto db = Connection();
	if (!db) {
		return {};
	}
	const auto transaction = Transaction(db);
	return Forget(
		db,
		"userId = ?1 AND dialogId = ?2",
		{ userId, dialogId });
}

} // namespace AyuMessageCache
''',

"Telegram/SourceFiles/ayu/data/chat_keeper.h": r'''// This is the source code of AyuGram for Desktop.
//
// We do not and cannot prevent the use of our code,
// but be respectful and credit the original author.
//
// Copyright @Radolyn, 2026
#pragma once

class History;
class HistoryItem;

namespace Main {
class Session;
} // namespace Main

namespace AyuMessages {

// Saves private messages while they still exist and brings back the chats
// that were deleted by the other side. All the heavy work is done in small
// portions and out of the main thread, so it never delays the start.
void startChatKeeper(not_null<Main::Session*> session);

// The server has sent all messages it has between minId and maxId (0 means
// no limit). Saved messages that are not among them were deleted.
void applyServerSlice(
	not_null<History*> history,
	const QVector<MTPMessage> &slice,
	MsgId minId,
	MsgId maxId);
void saveServerSlice(
	not_null<History*> history,
	const QVector<MTPMessage> &slice);

void saveEdited(not_null<HistoryItem*> item);

// Messages were deleted, but some of them are not loaded right now.
void markNotLoadedDeleted(
	not_null<Main::Session*> session,
	const QVector<MTPint> &ids);

// Returns true if this deleted message is already completely saved.
[[nodiscard]] bool markDeletedIfSaved(not_null<HistoryItem*> item);

// Whatever the user deletes on this computer should never come back.
void forgetOwnDeleted(
	not_null<History*> history,
	const QVector<MTPint> &ids);
void forgetOwnDeletedPeriod(
	not_null<History*> history,
	TimeId minDate,
	TimeId maxDate);
void forgetOwnDeletedChat(not_null<History*> history);

} // namespace AyuMessages
''',

"Telegram/SourceFiles/ayu/data/chat_keeper.cpp": r'''// This is the source code of AyuGram for Desktop.
//
// We do not and cannot prevent the use of our code,
// but be respectful and credit the original author.
//
// Copyright @Radolyn, 2026
#include "ayu/data/chat_keeper.h"

#include "apiwrap.h"
#include "ayu/ayu_settings.h"
#include "ayu/data/deleted_injector.h"
#include "ayu/data/deleted_media.h"
#include "ayu/data/message_cache.h"
#include "ayu/data/messages_storage.h"
#include "ayu/utils/telegram_helpers.h"
#include "base/call_delayed.h"
#include "base/timer.h"
#include "base/unixtime.h"
#include "data/data_changes.h"
#include "data/data_document.h"
#include "data/data_document_media.h"
#include "data/data_file_origin.h"
#include "data/data_folder.h"
#include "data/data_media_types.h"
#include "data/data_photo.h"
#include "data/data_photo_media.h"
#include "data/data_session.h"
#include "data/data_user.h"
#include "dialogs/dialogs_indexed_list.h"
#include "dialogs/dialogs_main_list.h"
#include "dialogs/dialogs_row.h"
#include "history/history.h"
#include "history/history_item.h"
#include "main/main_session.h"
#include "ui/image/image.h"

#include <QtCore/QFile>
#include <QtCore/QJsonDocument>
#include <QtCore/QJsonObject>

namespace AyuMessages {
namespace {

using AyuMessageCache::KeptChat;
using AyuMessageCache::KeptPeer;

// Chats with deleted messages are checked first, that takes one light
// request for fifty chats. The rest of the saved chats are checked later.
constexpr auto kFirstCheckDelay = 3 * crl::time(1000);
constexpr auto kSecondCheckDelay = 25 * crl::time(1000);
constexpr auto kNextCheckDelay = 60 * crl::time(1000);
constexpr auto kNextCheckAttempts = 10;
constexpr auto kChatsPerRequest = 50;
constexpr auto kCheckRequestDelay = crl::time(1000);

// New messages of not opened chats are saved one chat at a time.
constexpr auto kSyncStartDelay = 12 * crl::time(1000);
constexpr auto kSyncStep = 2 * crl::time(1000);
constexpr auto kSyncIdleStep = 60 * crl::time(1000);
constexpr auto kSyncFloodStep = 300 * crl::time(1000);
constexpr auto kSyncMessages = 100;
constexpr auto kSyncChatsLimit = 200;

constexpr auto kMaxMediaSize = int64(10 * 1024 * 1024);
constexpr auto kMediaTimeout = 300 * crl::time(1000);
constexpr auto kRecentMediaPeriod = TimeId(3 * 86400);

constexpr auto kMigrateRows = 200;
constexpr auto kMigrateDelay = crl::time(100);

// Chats that can't be requested from the server are loaded by small slices.
constexpr auto kOfflineSlices = 40;
constexpr auto kOfflineDelay = crl::time(100);

// The database is written from here one task after another.
[[nodiscard]] crl::queue &Queue() {
	static const auto result = new crl::queue();
	return *result;
}

[[nodiscard]] bool ShouldKeep(not_null<PeerData*> peer) {
	const auto user = peer->asUser();
	if (!user || user->isSelf() || peer->isForum()) {
		return false;
	}
	const auto &settings = AyuSettings::getInstance();
	return settings.saveDeletedMessages()
		&& !settings.isDeletedSavingExcluded(getDialogIdFromPeer(peer))
		&& (!user->isBot() || settings.saveForBots());
}

[[nodiscard]] bool ShouldKeep(not_null<HistoryItem*> item) {
	if (!item->isRegular()
		|| item->isService()
		|| item->isDeleted()
		|| !ShouldKeep(item->history()->peer)) {
		return false;
	}
	const auto media = item->media();
	return !media || !media->ttlSeconds();
}

void RemoveFiles(std::vector<AyuMessageCache::MediaFiles> &&files) {
	for (auto &file : files) {
		auto message = AyuMessageBase();
		message.mediaPath = std::move(file.mediaPath);
		message.hqThumbPath = std::move(file.hqThumbPath);
		removeSavedMedia(message);
	}
}

// The previous version of this feature kept names of the chats there.
[[nodiscard]] QJsonObject ReadOldKeptChats(ID userId) {
	auto file = QFile(u"./tdata/ayu_kept_chats.json"_q);
	if (!file.open(QIODevice::ReadOnly)) {
		return QJsonObject();
	}
	return QJsonDocument::fromJson(file.readAll()).object().value(
		QString::number(userId)).toObject();
}

[[nodiscard]] std::vector<KeptChat> ReadChats(ID userId) {
	auto result = AyuMessageCache::chats(userId);
	auto old = std::optional<QJsonObject>();
	auto found = std::vector<KeptPeer>();
	for (auto &chat : result) {
		auto &peer = chat.peer;
		if (peer.accessHash) {
			continue;
		} else if (!old) {
			old = ReadOldKeptChats(userId);
		}
		const auto data = old->value(
			QString::number(peer.dialogId)).toObject();
		if (data.isEmpty()) {
			continue;
		}
		peer.accessHash = ID(
			data.value(u"hash"_q).toString().toULongLong());
		peer.firstName = data.value(u"first"_q).toString().toStdString();
		peer.lastName = data.value(u"last"_q).toString().toStdString();
		peer.username = data.value(u"username"_q).toString().toStdString();
		found.push_back(peer);
	}
	AyuMessageCache::savePeers(userId, found);
	return result;
}

class Keeper final : public base::has_weak_ptr {
public:
	explicit Keeper(not_null<Main::Session*> session);
	~Keeper();

	[[nodiscard]] static Keeper *Find(not_null<Main::Session*> session);

	void applyServerSlice(
		not_null<History*> history,
		const QVector<MTPMessage> &slice,
		MsgId minId,
		MsgId maxId);
	void saveServerSlice(
		not_null<History*> history,
		const QVector<MTPMessage> &slice);
	void save(not_null<HistoryItem*> item);
	void markNotLoadedDeleted(const QVector<MTPint> &ids);
	void forget(Fn<std::vector<AyuMessageCache::MediaFiles>()> method);

	[[nodiscard]] ID userId() const {
		return _userId;
	}

private:
	struct PendingMedia {
		FullMsgId itemId;
		std::shared_ptr<Data::PhotoMedia> photo;
		std::shared_ptr<Data::DocumentMedia> document;
		QString path;
		crl::time till = 0;
	};

	void migrateOldRows();

	void added(not_null<HistoryItem*> item);
	void remember(not_null<UserData*> user);
	void scheduleFlush();
	void flush();

	void keepMedia(not_null<HistoryItem*> item);
	void checkMedia();
	[[nodiscard]] bool storeMedia(const PendingMedia &pending);

	void check(bool onlyWithDeleted);
	void checkNextChats();
	void checkOnServer(std::vector<KeptChat> chats);
	void deletedOnServer(const KeptChat &chat, bool confirmed);
	void showChat(
		const KeptChat &chat,
		const DeletedMessage &last,
		bool confirmed);
	void loadOffline();
	[[nodiscard]] bool isShown(const KeptChat &chat) const;
	[[nodiscard]] not_null<UserData*> applyPeer(const KeptPeer &peer);

	void sync();
	[[nodiscard]] History *chooseForSync();
	void requestSync(not_null<History*> history);
	void applySync(
		not_null<History*> history,
		MsgId since,
		MsgId till,
		const MTPmessages_Messages &result);
	[[nodiscard]] MsgId syncedTill(PeerId peerId) const;
	void setSyncedTill(PeerId peerId, MsgId id);

	const not_null<Main::Session*> _session;
	const ID _userId = 0;

	std::vector<DeletedMessage> _messages;
	std::vector<KeptPeer> _peers;
	base::flat_map<ID, int> _syncedChanges;
	bool _flushScheduled = false;

	base::flat_map<PeerId, std::array<QString, 4>> _remembered;
	std::vector<PendingMedia> _media;

	std::vector<KeptChat> _toCheck;
	base::Timer _checkTimer;
	base::Timer _checkNextTimer;
	int _checkAttempts = 0;

	std::vector<std::pair<not_null<History*>, int>> _offline;
	base::Timer _offlineTimer;

	bool _syncedLoaded = false;
	base::flat_map<PeerId, MsgId> _syncedTill;
	base::flat_set<PeerId> _syncRequested;
	base::flat_set<PeerId> _syncFinished;
	base::Timer _syncTimer;
	int _syncCount = 0;

	rpl::lifetime _lifetime;

};

base::flat_map<not_null<Main::Session*>, Keeper*> Keepers;

Keeper::Keeper(not_null<Main::Session*> session)
: _session(session)
, _userId(session->userId().bare & PeerId::kChatTypeMask)
, _checkTimer([=] { check(false); })
, _checkNextTimer([=] { checkNextChats(); })
, _offlineTimer([=] { loadOffline(); })
, _syncTimer([=] { sync(); }) {
	Keepers[session] = this;

	using Flag = Data::MessageUpdate::Flag;
	rpl::merge(
		session->changes().realtimeMessageUpdates(Flag::NewAdded),
		session->changes().realtimeMessageUpdates(Flag::NewMaybeAdded)
	) | rpl::on_next([=](const Data::MessageUpdate &update) {
		added(update.item);
	}, _lifetime);

	session->downloaderTaskFinished(
	) | rpl::on_next([=] {
		checkMedia();
	}, _lifetime);

	migrateOldRows();
	base::call_delayed(kFirstCheckDelay, this, [=] {
		check(true);
		_checkTimer.callOnce(kSecondCheckDelay);
	});
	_syncTimer.callOnce(kSyncStartDelay);
}

Keeper::~Keeper() {
	Keepers.remove(_session);

	// Everything should be written before the application is closed.
	flush();
	Queue().sync([] {});
}

Keeper *Keeper::Find(not_null<Main::Session*> session) {
	const auto i = Keepers.find(session);
	return (i != end(Keepers)) ? i->second : nullptr;
}

void Keeper::migrateOldRows() {
	Queue().async([weak = base::make_weak(this)] {
		if (!AyuMessageCache::migrateOldRows(kMigrateRows)) {
			return;
		}
		crl::on_main(weak, [=] {
			base::call_delayed(kMigrateDelay, weak, [=] {
				if (const auto strong = weak.get()) {
					strong->migrateOldRows();
				}
			});
		});
	});
}

void Keeper::added(not_null<HistoryItem*> item) {
	if (!ShouldKeep(item)) {
		return;
	}
	const auto peer = item->history()->peer;
	remember(peer->asUser());
	save(item);
	keepMedia(item);
	if (_syncFinished.contains(peer->id)) {
		setSyncedTill(peer->id, item->id);
	}
}

void Keeper::remember(not_null<UserData*> user) {
	if (!user->isLoaded() || !user->accessHash()) {
		return;
	}
	auto data = std::array<QString, 4>{ {
		QString::number(user->accessHash()),
		user->firstName,
		user->lastName,
		user->username(),
	} };
	auto &known = _remembered[user->id];
	if (known == data) {
		return;
	}
	_peers.push_back({
		.dialogId = getDialogIdFromPeer(user),
		.accessHash = ID(user->accessHash()),
		.firstName = data[1].toStdString(),
		.lastName = data[2].toStdString(),
		.username = data[3].toStdString(),
	});
	known = std::move(data);
	scheduleFlush();
}

void Keeper::save(not_null<HistoryItem*> item) {
	auto message = DeletedMessage();
	mapForCache(item, message);
	if (message.text.empty() && !message.documentType) {
		return;
	}
	_messages.push_back(std::move(message));
	scheduleFlush();
}

void Keeper::scheduleFlush() {
	// Many messages may come at once, write them together.
	if (!_flushScheduled) {
		_flushScheduled = true;
		crl::on_main(this, [=] { flush(); });
	}
}

void Keeper::flush() {
	_flushScheduled = false;
	if (_messages.empty() && _peers.empty() && _syncedChanges.empty()) {
		return;
	}
	Queue().async([
		userId = _userId,
		messages = base::take(_messages),
		peers = base::take(_peers),
		synced = base::take(_syncedChanges)
	] {
		AyuMessageCache::savePeers(userId, peers);
		AyuMessageCache::saveMessages(messages);
		for (const auto &[dialogId, messageId] : synced) {
			AyuMessageCache::saveSyncedTill(userId, dialogId, messageId);
		}
	});
}

void Keeper::keepMedia(not_null<HistoryItem*> item) {
	const auto path = savedMediaPath(item);
	if (path.isEmpty() || QFile::exists(path)) {
		return;
	}
	const auto itemId = item->fullId();
	if (ranges::contains(_media, itemId, &PendingMedia::itemId)) {
		return;
	}
	auto pending = PendingMedia{
		.itemId = itemId,
		.path = path,
		.till = crl::now() + kMediaTimeout,
	};
	const auto media = item->media();
	if (const auto photo = media->photo()) {
		pending.photo = photo->createMediaView();
		pending.photo->wanted(Data::PhotoSize::Large, itemId);
	} else if (const auto document = media->document()) {
		if (document->size <= 0 || document->size > kMaxMediaSize) {
			return;
		}
		document->forceToCache(true);
		pending.document = document->createMediaView();
		pending.document->thumbnailWanted(itemId);
		document->save(itemId, QString(), LoadFromCloudOrLocal, true);
	} else {
		return;
	}
	if (!storeMedia(pending)) {
		_media.push_back(std::move(pending));
	}
}

void Keeper::checkMedia() {
	if (_media.empty()) {
		return;
	}
	const auto now = crl::now();
	_media.erase(ranges::remove_if(_media, [&](const PendingMedia &pending) {
		return storeMedia(pending) || (pending.till < now);
	}), end(_media));
}

bool Keeper::storeMedia(const PendingMedia &pending) {
	auto bytes = QByteArray();
	auto file = QString();
	auto image = QImage();
	auto thumbnail = QImage();
	if (const auto photo = pending.photo.get()) {
		if (!photo->loaded()) {
			return false;
		}
		bytes = photo->imageBytes(Data::PhotoSize::Large);
		if (bytes.isEmpty()) {
			if (const auto large = photo->image(Data::PhotoSize::Large)) {
				image = large->original();
			}
		}
	} else if (const auto document = pending.document.get()) {
		if (!document->loaded(true)) {
			return false;
		}
		bytes = document->bytes();
		if (bytes.isEmpty()) {
			file = document->owner()->filepath(true);
		}
		if (const auto preview = document->thumbnail()) {
			thumbnail = preview->original();
		}
	}
	const auto dialogId = ID(peerToUser(pending.itemId.peer).bare);
	const auto messageId = int(pending.itemId.msg.bare);
	Queue().async([
		=,
		userId = _userId,
		path = pending.path
	] {
		auto files = AyuMessageCache::MediaFiles();
		if (writeSavedMedia(path, bytes, file, image, thumbnail, files)) {
			AyuMessageCache::saveMedia(userId, dialogId, messageId, files);
		}
	});
	return true;
}

void Keeper::check(bool onlyWithDeleted) {
	flush();
	Queue().async([=, userId = _userId, weak = base::make_weak(this)] {
		crl::on_main(weak, [=, chats = ReadChats(userId)]() mutable {
			if (!_syncedLoaded) {
				_syncedLoaded = true;
				for (const auto &chat : chats) {
					_syncedTill.emplace(
						peerFromUser(UserId(uint64(chat.peer.dialogId))),
						MsgId(chat.syncedTill));
				}
			}
			if (!AyuSettings::getInstance().restoreDeletedInChat()) {
				return;
			}
			chats.erase(ranges::remove_if(chats, [&](const KeptChat &chat) {
				return isShown(chat)
					|| (onlyWithDeleted && !chat.lastDeletedId);
			}), end(chats));

			// The most recent chats go first.
			ranges::sort(chats, ranges::greater(), [](const KeptChat &chat) {
				return std::max(chat.lastDeletedId, chat.lastCachedId);
			});
			_toCheck = std::move(chats);
			checkNextChats();
		});
	});
}

bool Keeper::isShown(const KeptChat &chat) const {
	const auto dialogId = chat.peer.dialogId;
	if (dialogId <= 0 || dialogId == _userId) {
		return true; // Only private chats, without Saved Messages.
	}
	const auto &settings = AyuSettings::getInstance();
	if (!settings.saveDeletedMessages()
		|| settings.isDeletedSavingExcluded(dialogId)) {
		return true;
	}
	const auto history = _session->data().historyLoaded(
		peerFromUser(UserId(uint64(dialogId))));
	return history && history->lastMessage();
}

not_null<UserData*> Keeper::applyPeer(const KeptPeer &peer) {
	const auto user = _session->data().user(UserId(uint64(peer.dialogId)));
	if (user->isLoaded()) {
		return user;
	}
	const auto first = QString::fromStdString(peer.firstName);
	const auto last = QString::fromStdString(peer.lastName);
	user->setName(
		((first.isEmpty() && last.isEmpty())
			? u"ID %1"_q.arg(peer.dialogId)
			: first),
		last,
		QString(),
		QString::fromStdString(peer.username));
	if (peer.accessHash) {
		user->setAccessHash(uint64(peer.accessHash));
	}
	user->setLoadedStatus(PeerData::LoadedStatus::Normal);
	return user;
}

void Keeper::checkNextChats() {
	auto portion = std::vector<KeptChat>();
	auto postponed = false;
	while (!_toCheck.empty() && portion.size() < kChatsPerRequest) {
		auto chat = std::move(_toCheck.front());
		_toCheck.erase(begin(_toCheck));
		if (isShown(chat)) {
			continue;
		}
		const auto user = _session->data().userLoaded(
			UserId(uint64(chat.peer.dialogId)));
		if (chat.peer.accessHash || (user && user->accessHash())) {
			portion.push_back(std::move(chat));
		} else if (!chat.lastDeletedId) {
			continue;
		} else if (_session->data().chatsListLoaded()) {
			// The server can't be asked about this one, but all the
			// existing chats are loaded and it is not among them.
			deletedOnServer(chat, false);
		} else {
			postponed = true;
		}
	}
	if (!portion.empty()) {
		checkOnServer(std::move(portion));
	}
	if (!_toCheck.empty()) {
		_checkNextTimer.callOnce(kCheckRequestDelay);
	} else if (postponed
		&& !_checkTimer.isActive()
		&& ++_checkAttempts < kNextCheckAttempts) {
		_checkTimer.callOnce(kNextCheckDelay);
	}
}

void Keeper::checkOnServer(std::vector<KeptChat> chats) {
	auto peers = QVector<MTPInputDialogPeer>();
	peers.reserve(chats.size());
	for (const auto &chat : chats) {
		peers.push_back(MTP_inputDialogPeer(applyPeer(chat.peer)->input()));
	}
	_session->api().request(MTPmessages_GetPeerDialogs(
		MTP_vector<MTPInputDialogPeer>(std::move(peers))
	)).done(crl::guard(this, [=](const MTPmessages_PeerDialogs &result) {
		const auto &data = result.data();
		_session->data().processUsers(data.vusers());

		auto existing = base::flat_set<PeerId>();
		for (const auto &dialog : data.vdialogs().v) {
			dialog.match([&](const MTPDdialog &data) {
				if (data.vtop_message().v > 0) {
					existing.emplace(peerFromMTP(data.vpeer()));
				}
			}, [](const auto &) {
			});
		}
		for (const auto &chat : chats) {
			const auto peerId = peerFromUser(
				UserId(uint64(chat.peer.dialogId)));
			if (!existing.contains(peerId) && !isShown(chat)) {
				deletedOnServer(chat, true);
			}
		}
	})).fail(crl::guard(this, [=](const MTP::Error &error) {
		LOG(("Chat Keeper: could not check %1 chats, %2."
			).arg(chats.size()
			).arg(error.type()));
		if (error.type().startsWith(u"FLOOD"_q)) {
			_toCheck.clear();
			_checkTimer.callOnce(kSyncFloodStep);
		} else if (chats.size() > 1) {
			// One wrong chat fails the whole request, find it.
			const auto middle = begin(chats) + (chats.size() / 2);
			checkOnServer({ begin(chats), middle });
			checkOnServer({ middle, end(chats) });
		} else if (chats.front().lastDeletedId) {
			// Nothing is known for sure, show only what is really deleted.
			deletedOnServer(chats.front(), false);
		}
	})).send();
}

void Keeper::deletedOnServer(const KeptChat &chat, bool confirmed) {
	flush();
	Queue().async([=, userId = _userId, weak = base::make_weak(this)] {
		const auto dialogId = chat.peer.dialogId;
		if (confirmed) {
			AyuMessageCache::markDialogDeleted(userId, dialogId);
		}
		auto last = AyuMessageCache::deletedSlice(
			userId,
			dialogId,
			0,
			0,
			1,
			true);
		if (last.empty()) {
			return;
		}
		crl::on_main(weak, [=, last = std::move(last.front())] {
			showChat(chat, last, confirmed);
		});
	});
}

void Keeper::showChat(
		const KeptChat &chat,
		const DeletedMessage &last,
		bool confirmed) {
	if (isShown(chat)) {
		return;
	}
	const auto user = applyPeer(chat.peer);
	const auto history = _session->data().history(user);
	history->applyDialogFields(
		nullptr,
		0,
		MsgId(last.messageId),
		MsgId(last.messageId));

	// Only the last message is created here, exactly like it is done for
	// the usual chats. The rest are loaded when the chat is opened.
	const auto item = _session->data().addNewMessage(
		deletedToMessage(history, last),
		MessageFlags(),
		NewMessageType::Last);
	if (!item) {
		return;
	} else if (!item->isDeleted()) {
		item->setDeleted();
	}
	if (!confirmed) {
		_offline.push_back({ history, kOfflineSlices });
		if (!_offlineTimer.isActive()) {
			_offlineTimer.callOnce(kOfflineDelay);
		}
	}
	history->updateChatListExistence();
	_session->data().sendHistoryChangeNotifications();
}

void Keeper::loadOffline() {
	if (_offline.empty()) {
		return;
	}
	// One slice for each of the chats, then the next slice for each of them.
	const auto [history, slicesLeft] = _offline.front();
	_offline.erase(begin(_offline));
	history->markLoadedAtTop();
	history->addOlderSlice(QVector<MTPMessage>());
	if (!history->loadedAtTop() && slicesLeft > 1) {
		_offline.push_back({ history, slicesLeft - 1 });
	}
	history->markLoadedAtTop();
	_session->data().sendHistoryChangeNotifications();
	if (!_offline.empty()) {
		_offlineTimer.callOnce(kOfflineDelay);
	}
}

MsgId Keeper::syncedTill(PeerId peerId) const {
	const auto i = _syncedTill.find(peerId);
	return (i != end(_syncedTill)) ? i->second : MsgId();
}

void Keeper::setSyncedTill(PeerId peerId, MsgId id) {
	auto &now = _syncedTill[peerId];
	if (now >= id) {
		return;
	}
	now = id;
	_syncedChanges[ID(peerToUser(peerId).bare)] = int(id.bare);
	scheduleFlush();
}

void Keeper::sync() {
	if (!_syncedLoaded) {
		_syncTimer.callOnce(kSyncStep);
	} else if (const auto history = chooseForSync()) {
		requestSync(history);
	} else if (_syncCount < kSyncChatsLimit) {
		_syncTimer.callOnce(kSyncIdleStep);
	}
}

History *Keeper::chooseForSync() {
	if (_syncCount >= kSyncChatsLimit) {
		return nullptr;
	}
	auto result = (History*)nullptr;
	const auto process = [&](not_null<Dialogs::MainList*> list) {
		for (const auto &row : list->indexed()->all()) {
			const auto history = row->history();
			if (!history || !ShouldKeep(history->peer)) {
				continue;
			}
			const auto peerId = history->peer->id;
			remember(history->peer->asUser());
			const auto last = history->lastServerMessage();
			if (!last || _syncRequested.contains(peerId)) {
				continue;
			} else if (last->id <= syncedTill(peerId)) {
				_syncFinished.emplace(peerId);
				continue;
			}
			// Unread chats are the most valuable, nobody has seen them yet.
			if (!result || (!result->unreadCount() && history->unreadCount())) {
				result = history;
			}
		}
	};
	process(_session->data().chatsList());
	if (const auto folder = _session->data().folderLoaded(
			Data::Folder::kId)) {
		process(_session->data().chatsList(folder));
	}
	return result;
}

void Keeper::requestSync(not_null<History*> history) {
	const auto peerId = history->peer->id;
	const auto since = syncedTill(peerId);
	const auto till = history->lastServerMessage()->id;
	_syncRequested.emplace(peerId);
	++_syncCount;
	_session->api().request(MTPmessages_GetHistory(
		history->peer->input(),
		MTP_int(0), // offset_id
		MTP_int(0), // offset_date
		MTP_int(0), // add_offset
		MTP_int(kSyncMessages),
		MTP_int(0), // max_id
		MTP_int(int(since.bare)), // min_id
		MTP_long(0) // hash
	)).done(crl::guard(this, [=](const MTPmessages_Messages &result) {
		applySync(history, since, till, result);
		_syncTimer.callOnce(kSyncStep);
	})).fail(crl::guard(this, [=](const MTP::Error &error) {
		_syncTimer.callOnce(error.type().startsWith(u"FLOOD"_q)
			? kSyncFloodStep
			: kSyncStep);
	})).send();
}

void Keeper::applySync(
		not_null<History*> history,
		MsgId since,
		MsgId till,
		const MTPmessages_Messages &result) {
	result.match([](const MTPDmessages_messagesNotModified &) {
	}, [&](const auto &data) {
		auto &owner = _session->data();
		owner.processUsers(data.vusers());
		owner.processChats(data.vchats());
		const auto recent = base::unixtime::now() - kRecentMediaPeriod;
		for (const auto &message : data.vmessages().v) {
			const auto item = owner.addNewMessage(
				message,
				MessageFlags(),
				NewMessageType::Existing);
			if (!item || !ShouldKeep(item)) {
				continue;
			}
			save(item);
			if (item->date() > recent
				&& (since || (!item->out() && item->unread(history)))) {
				keepMedia(item);
			}
		}
	});
	const auto peerId = history->peer->id;
	_syncFinished.emplace(peerId);
	setSyncedTill(peerId, till);
}

void Keeper::applyServerSlice(
		not_null<History*> history,
		const QVector<MTPMessage> &slice,
		MsgId minId,
		MsgId maxId) {
	const auto dialogId = getDialogIdFromPeer(history->peer);
	const auto saved = AyuMessageCache::savedIds(
		_userId,
		dialogId,
		int(minId.bare),
		int(maxId.bare));
	if (saved.empty()) {
		return;
	}
	auto existing = base::flat_set<int>();
	existing.reserve(slice.size());
	for (const auto &message : slice) {
		if (message.type() != mtpc_messageEmpty) {
			existing.emplace(int(IdFromMessage(message).bare));
		}
	}
	auto deleted = std::vector<int>();
	for (const auto id : saved) {
		if (existing.contains(id)) {
			continue;
		}
		// It could be received while this slice was being requested.
		const auto item = _session->data().message(history->peer, MsgId(id));
		if (!item || item->isDeleted()) {
			deleted.push_back(id);
		}
	}
	if (deleted.empty()) {
		return;
	} else if (!minId && !maxId && deleted.size() == saved.size()) {
		AyuMessageCache::markDialogDeleted(_userId, dialogId);
	} else {
		AyuMessageCache::markDeleted(_userId, deleted);
	}
}

void Keeper::saveServerSlice(
		not_null<History*> history,
		const QVector<MTPMessage> &slice) {
	const auto recent = base::unixtime::now() - kRecentMediaPeriod;
	for (const auto &message : slice) {
		const auto item = _session->data().message(
			history->peer,
			IdFromMessage(message));
		if (item && ShouldKeep(item)) {
			save(item);
			if (item->date() > recent) {
				keepMedia(item);
			}
		}
	}
}

void Keeper::markNotLoadedDeleted(const QVector<MTPint> &ids) {
	auto notLoaded = std::vector<int>();
	for (const auto &id : ids) {
		if (!_session->data().nonChannelMessage(id.v)) {
			notLoaded.push_back(id.v);
		}
	}
	if (notLoaded.empty()) {
		return;
	}
	flush();
	Queue().async([=, userId = _userId, weak = base::make_weak(this)] {
		const auto dialogs = AyuMessageCache::markDeleted(userId, notLoaded);
		if (dialogs.empty()) {
			return;
		}
		crl::on_main(weak, [=] {
			// The chat itself may be not in the list, add it in that case.
			const auto missing = ranges::any_of(dialogs, [&](ID dialogId) {
				return !isShown({ .peer = { .dialogId = dialogId } });
			});
			if (missing && !_checkNextTimer.isActive()) {
				check(true);
			}
		});
	});
}

void Keeper::forget(
		Fn<std::vector<AyuMessageCache::MediaFiles>()> method) {
	flush();
	Queue().async([=] {
		RemoveFiles(method());
	});
}

[[nodiscard]] Keeper *Find(not_null<History*> history) {
	return history->peer->isUser()
		? Keeper::Find(&history->session())
		: nullptr;
}

} // namespace

void startChatKeeper(not_null<Main::Session*> session) {
	session->lifetime().make_state<Keeper>(session);
}

void applyServerSlice(
		not_null<History*> history,
		const QVector<MTPMessage> &slice,
		MsgId minId,
		MsgId maxId) {
	if (const auto keeper = Find(history)) {
		if (ShouldKeep(history->peer)) {
			keeper->applyServerSlice(history, slice, minId, maxId);
		}
	}
}

void saveServerSlice(
		not_null<History*> history,
		const QVector<MTPMessage> &slice) {
	if (const auto keeper = slice.isEmpty() ? nullptr : Find(history)) {
		keeper->saveServerSlice(history, slice);
	}
}

void saveEdited(not_null<HistoryItem*> item) {
	if (const auto keeper = Find(item->history())) {
		if (ShouldKeep(item)) {
			keeper->save(item);
		}
	}
}

void markNotLoadedDeleted(
		not_null<Main::Session*> session,
		const QVector<MTPint> &ids) {
	if (!AyuSettings::getInstance().saveDeletedMessages()) {
		return;
	} else if (const auto keeper = Keeper::Find(session)) {
		keeper->markNotLoadedDeleted(ids);
	}
}

bool markDeletedIfSaved(not_null<HistoryItem*> item) {
	const auto history = item->history();
	const auto keeper = item->isRegular() ? Find(history) : nullptr;
	return keeper && AyuMessageCache::markDeletedIfSaved(
		keeper->userId(),
		getDialogIdFromPeer(history->peer),
		int(item->id.bare));
}

void forgetOwnDeleted(
		not_null<History*> history,
		const QVector<MTPint> &ids) {
	if (const auto keeper = Find(history)) {
		auto list = std::vector<int>();
		list.reserve(ids.size());
		for (const auto &id : ids) {
			list.push_back(id.v);
		}
		keeper->forget([userId = keeper->userId(), list] {
			return AyuMessageCache::forgetMessages(userId, list);
		});
	}
}

void forgetOwnDeletedPeriod(
		not_null<History*> history,
		TimeId minDate,
		TimeId maxDate) {
	if (const auto keeper = Find(history)) {
		const auto dialogId = getDialogIdFromPeer(history->peer);
		keeper->forget([=, userId = keeper->userId()] {
			return AyuMessageCache::forgetPeriod(
				userId,
				dialogId,
				minDate,
				maxDate);
		});
	}
}

void forgetOwnDeletedChat(not_null<History*> history) {
	if (const auto keeper = Find(history)) {
		// Right now, otherwise they could be shown in the cleared chat.
		RemoveFiles(AyuMessageCache::forgetDialog(
			keeper->userId(),
			getDialogIdFromPeer(history->peer)));
		keeper->forget([
			userId = keeper->userId(),
			dialogId = getDialogIdFromPeer(history->peer)
		] {
			return AyuMessageCache::forgetDialog(userId, dialogId);
		});
	}
}

} // namespace AyuMessages
''',

}

# file -> [(old text, new text), ...]
PATCHES = [
("Telegram/CMakeLists.txt", [
(r'''        ayu/data/deleted_injector.cpp
        ayu/data/deleted_injector.h
''',
r'''        ayu/data/deleted_injector.cpp
        ayu/data/deleted_injector.h
        ayu/data/message_cache.cpp
        ayu/data/message_cache.h
        ayu/data/chat_keeper.cpp
        ayu/data/chat_keeper.h
'''),

]),

("Telegram/SourceFiles/ayu/data/messages_storage.h", [
(r'''void addDeletedMessage(not_null<HistoryItem*> item);
''',
r'''void addDeletedMessage(not_null<HistoryItem*> item);
void mapForCache(not_null<HistoryItem*> item, DeletedMessage &message);
'''),

]),

("Telegram/SourceFiles/ayu/data/messages_storage.cpp", [
(r'''#include "ayu/data/ayu_database.h"
#include "ayu/data/deleted_media.h"
''',
r'''#include "ayu/data/ayu_database.h"
#include "ayu/data/chat_keeper.h"
#include "ayu/data/deleted_media.h"
'''),

(r'''void map(not_null<HistoryItem*> item, AyuMessageBase &message) {
	const ID userId''',
r'''void mapWithoutMedia(not_null<HistoryItem*> item, AyuMessageBase &message) {
	const ID userId'''),

(r'''	message.textEntities = serializedText.second;

	saveMediaForMessage(item, message);
}
''',
r'''	message.textEntities = serializedText.second;
}

void map(not_null<HistoryItem*> item, AyuMessageBase &message) {
	mapWithoutMedia(item, message);
	saveMediaForMessage(item, message);
}

void mapForCache(not_null<HistoryItem*> item, DeletedMessage &message) {
	mapWithoutMedia(item, message);
	if (!item->Get<HistoryMessageEdited>()) {
		message.editDate = 0;
	}
	fillMediaInfo(item, message);
}
'''),

(r'''void addDeletedMessage(not_null<HistoryItem*> item) {
	DeletedMessage message;
''',
r'''void addDeletedMessage(not_null<HistoryItem*> item) {
	if (markDeletedIfSaved(item)) {
		return;
	}
	DeletedMessage message;
'''),

]),

("Telegram/SourceFiles/ayu/data/deleted_media.h", [
(r'''#include "ayu/data/entities.h"
''',
r'''#include "ayu/data/entities.h"
#include "ayu/data/message_cache.h"
'''),

(r'''void saveMediaForMessage(not_null<HistoryItem*> item, AyuMessageBase &message);
''',
r'''void saveMediaForMessage(not_null<HistoryItem*> item, AyuMessageBase &message);

// Everything about the media, except the media itself.
void fillMediaInfo(not_null<HistoryItem*> item, AyuMessageBase &message);

// Empty if the media of this message should not be saved.
[[nodiscard]] QString savedMediaPath(not_null<HistoryItem*> item);

// Can be called from any thread.
[[nodiscard]] bool writeSavedMedia(
	const QString &path,
	const QByteArray &bytes,
	const QString &copyFrom,
	const QImage &image,
	const QImage &thumbnail,
	AyuMessageCache::MediaFiles &files);
'''),

]),

("Telegram/SourceFiles/ayu/data/deleted_media.cpp", [
(r'''#include "ayu/data/ayu_database.h"

#include "base/call_delayed.h"
''',
r'''#include "ayu/data/ayu_database.h"
#include "ayu/utils/telegram_helpers.h"

#include "base/call_delayed.h"
'''),

(r'''void saveMediaForMessage(not_null<HistoryItem*> item, AyuMessageBase &message) {
	message.mediaPath = "/";
''',
r'''void fillMediaInfo(not_null<HistoryItem*> item, AyuMessageBase &message) {
	message.mediaPath = "/";
	message.documentType = int(SavedMediaType::None);
	message.hqThumbPath.clear();
	message.mimeType.clear();
	message.documentSerialized.clear();

	const auto media = item->media();
	if (!media) {
		return;
	} else if (media->photo()) {
		if (KindAllowed(MediaKind::Photo)) {
			message.documentType = int(SavedMediaType::Photo);
			message.mimeType = "image/jpeg";
		}
	} else if (const auto document = media->document()) {
		if (KindAllowed(KindOf(document))) {
			message.documentType = int(SavedMediaType::Document);
			message.mimeType = document->mimeString().toStdString();
			message.documentSerialized = SerializeDocument(document);
		}
	}
}

QString savedMediaPath(not_null<HistoryItem*> item) {
	const auto media = item->media();
	if (!media) {
		return QString();
	}
	const auto history = item->history();
	const auto base = MessageFolder(
		history->session().userId().bare & PeerId::kChatTypeMask,
		getDialogIdFromPeer(history->peer)
	) + QString::number(item->id.bare);
	if (media->photo()) {
		return KindAllowed(MediaKind::Photo) ? (base + u".jpg"_q) : QString();
	}
	const auto document = media->document();
	return (document && KindAllowed(KindOf(document)))
		? (base + ExtensionFor(document, u".bin"_q))
		: QString();
}

bool writeSavedMedia(
		const QString &path,
		const QByteArray &bytes,
		const QString &copyFrom,
		const QImage &image,
		const QImage &thumbnail,
		AyuMessageCache::MediaFiles &files) {
	auto preview = thumbnail;
	if (!bytes.isEmpty()) {
		if (!WriteBytes(path, bytes)) {
			return false;
		}
	} else if (!image.isNull()) {
		if (!WriteBytes(path, EncodeJpeg(image, 92))) {
			return false;
		}
		preview = image;
	} else if (!copyFrom.isEmpty()) {
		QDir().mkpath(QFileInfo(path).absolutePath());
		if (!QFile::exists(path) && !QFile::copy(copyFrom, path)) {
			return false;
		}
	} else {
		return false;
	}
	if (preview.isNull() && path.endsWith(u".jpg"_q)) {
		preview = QImage::fromData(bytes);
	}
	auto message = AyuMessageBase();
	SaveThumbnail(preview, path.left(path.lastIndexOf('.')), message);
	files.mediaPath = RelativeFromAbsolute(path).toStdString();
	files.hqThumbPath = message.hqThumbPath;
	return true;
}

void saveMediaForMessage(not_null<HistoryItem*> item, AyuMessageBase &message) {
	message.mediaPath = "/";
'''),

]),

("Telegram/SourceFiles/ayu/data/deleted_injector.h", [
(r'''class History;

namespace AyuMessages {

//
[[nodiscard]] QVector<MTPMessage> mergeDeletedIntoSlice(
	not_null<History*> history,
	const QVector<MTPMessage> &slice,
	MsgId minId,
	MsgId maxId);
''',
r'''#include "ayu/data/entities.h"

class History;

namespace AyuMessages {

enum class SliceSide {
	Older,
	Newer,
};

// Adds the nearest deleted messages between minId and maxId to the slice,
// zero in maxId means there is no limit. If there are too many of them, the
// rest of the slice is dropped, because it will be requested once again.
[[nodiscard]] QVector<MTPMessage> mergeDeletedIntoSlice(
	not_null<History*> history,
	const QVector<MTPMessage> &slice,
	MsgId minId,
	MsgId maxId,
	SliceSide side);

[[nodiscard]] MTPMessage deletedToMessage(
	not_null<History*> history,
	const AyuMessageBase &message);
'''),

]),

("Telegram/SourceFiles/ayu/data/deleted_injector.cpp", [
(r'''#include "ayu/data/deleted_media.h"
#include "ayu/data/messages_storage.h"
''',
r'''#include "ayu/data/deleted_media.h"
#include "ayu/data/message_cache.h"
#include "ayu/data/messages_storage.h"
'''),

(r'''constexpr auto kMaxInjectedPerSlice = 200;
''',
r'''constexpr auto kMaxInjectedPerSlice = 50;
'''),

(r'''		MsgId minId,
		MsgId maxId) {
	const auto &settings = AyuSettings::getInstance();
	if (!settings.saveDeletedMessages()
		|| !settings.restoreDeletedInChat()
		|| minId <= 0
		|| (maxId && maxId < minId)) {
		return slice;
	}
''',
r'''		MsgId minId,
		MsgId maxId,
		SliceSide side) {
	const auto &settings = AyuSettings::getInstance();
	if (!settings.saveDeletedMessages()
		|| !settings.restoreDeletedInChat()
		|| (maxId && maxId < minId)) {
		return slice;
	}
'''),

(r'''	const auto stored = getDeletedMessages(
		peer,
		0,
		ID(minId.bare) - 1,
		maxId ? (ID(maxId.bare) + 1) : ID(0),
		kMaxInjectedPerSlice);
	if (stored.empty()) {
		return slice;
	}

	auto result = slice;
	auto injected = 0;
''',
r'''	const auto older = (side == SliceSide::Older);
	const ID userId = history->session().userId().bare & PeerId::kChatTypeMask;
	auto stored = AyuMessageCache::deletedSlice(
		userId,
		getDialogIdFromPeer(peer),
		int(minId.bare),
		int(maxId.bare),
		kMaxInjectedPerSlice + 1,
		older);
	if (stored.empty()) {
		return slice;
	}

	auto result = slice;
	auto injected = 0;
	if (stored.size() > kMaxInjectedPerSlice) {
		// The list is sorted from the newest to the oldest message.
		stored.erase(older ? (stored.end() - 1) : stored.begin());
		const auto till = MsgId(older
			? stored.back().messageId
			: stored.front().messageId);
		result.erase(ranges::remove_if(result, [&](const MTPMessage &message) {
			const auto id = IdFromMessage(message);
			return older ? (id < till) : (id > till);
		}), result.end());
	}
'''),

(r'''		} else if (history->owner().message(peer->id, id)) {
			continue;
		}
''',
r'''		}
		const auto existing = history->owner().message(peer->id, id);
		if (existing && existing->mainView()) {
			continue;
		}
'''),

(r'''	if (!injected) {
		return slice;
	}
	ranges::sort(''',
r'''	if (!injected && result.size() == slice.size()) {
		return slice;
	}
	ranges::sort('''),

(r'''void markInjectedAsDeleted(not_null<History*> history) {
''',
r'''MTPMessage deletedToMessage(
		not_null<History*> history,
		const AyuMessageBase &message) {
	return BuildMessage(history, message);
}

void markInjectedAsDeleted(not_null<History*> history) {
'''),

]),

("Telegram/SourceFiles/history/history.cpp", [
(r'''#include "ayu/ayu_settings.h"
#include "ayu/data/deleted_injector.h"
''',
r'''#include "ayu/ayu_settings.h"
#include "ayu/data/chat_keeper.h"
#include "ayu/data/deleted_injector.h"
'''),

(r'''	auto slice = sliceFromServer;
	if (!slice.isEmpty()) {
		auto sliceMin = MsgId();
		auto sliceMax = MsgId();
		for (const auto &message : slice) {
			const auto id = IdFromMessage(message);
			if (!sliceMin || id < sliceMin) sliceMin = id;
			if (id > sliceMax) sliceMax = id;
		}
		const auto existingMin = isEmpty() ? MsgId() : minMsgId();
		const auto upper = existingMin
			? (existingMin - 1)
			: (loadedAtBottom() ? MsgId() : sliceMax);
		slice = AyuMessages::mergeDeletedIntoSlice(
			this,
			slice,
			sliceMin,
			upper);
	}

	if (slice.isEmpty()) {
		_loadedAtTop = true;
''',
r'''	auto slice = sliceFromServer;
	{
		auto sliceMin = MsgId();
		auto sliceMax = MsgId();
		for (const auto &message : slice) {
			const auto id = IdFromMessage(message);
			if (!sliceMin || id < sliceMin) sliceMin = id;
			if (id > sliceMax) sliceMax = id;
		}
		const auto existingMin = isEmpty() ? MsgId() : minMsgId();
		const auto last = lastServerMessage();
		const auto upper = existingMin
			? (existingMin - 1)
			: (slice.isEmpty()
				|| loadedAtBottom()
				|| (last && last->id <= sliceMax))
			? MsgId()
			: sliceMax;
		if (existingMin != 1) {
			if (!_loadedAtTop) {
				AyuMessages::applyServerSlice(this, slice, sliceMin, upper);
			}
			slice = AyuMessages::mergeDeletedIntoSlice(
				this,
				slice,
				sliceMin,
				upper,
				AyuMessages::SliceSide::Older);
		}
		if (sliceFromServer.isEmpty() && !slice.isEmpty()) {
			// There can be even more deleted messages.
			_loadedAtTop = false;
		}
	}

	if (slice.isEmpty()) {
		_loadedAtTop = true;
'''),

(r'''		_loadedAtTop = true;
		addEdgesToSharedMedia();
	}
	AyuMessages::markInjectedAsDeleted(this);
	checkLocalMessages();
''',
r'''		_loadedAtTop = true;
		addEdgesToSharedMedia();
	}
	AyuMessages::markInjectedAsDeleted(this);
	AyuMessages::saveServerSlice(this, sliceFromServer);
	checkLocalMessages();
'''),

(r'''	auto slice = sliceFromServer;
	if (!slice.isEmpty()) {
		auto sliceMin = MsgId();
		auto sliceMax = MsgId();
		for (const auto &message : slice) {
			const auto id = IdFromMessage(message);
			if (!sliceMin || id < sliceMin) sliceMin = id;
			if (id > sliceMax) sliceMax = id;
		}
		const auto existingMax = isEmpty() ? MsgId() : maxMsgId();
		slice = AyuMessages::mergeDeletedIntoSlice(
			this,
			slice,
			existingMax ? (existingMax + 1) : sliceMin,
			sliceMax);
	}
''',
r'''	auto slice = sliceFromServer;
	{
		auto sliceMin = MsgId();
		auto sliceMax = MsgId();
		for (const auto &message : slice) {
			const auto id = IdFromMessage(message);
			if (!sliceMin || id < sliceMin) sliceMin = id;
			if (id > sliceMax) sliceMax = id;
		}
		const auto existingMax = isEmpty() ? MsgId() : maxMsgId();
		const auto lower = existingMax ? (existingMax + 1) : sliceMin;
		const auto last = lastServerMessage();
		const auto upper = (slice.isEmpty() || (last && last->id <= sliceMax))
			? MsgId()
			: sliceMax;
		if (lower) {
			if (!wasLoadedAtBottom) {
				AyuMessages::applyServerSlice(this, slice, lower, upper);
			}
			slice = AyuMessages::mergeDeletedIntoSlice(
				this,
				slice,
				lower,
				upper,
				AyuMessages::SliceSide::Newer);
		}
	}
'''),

(r'''		addToSharedMedia(added);
		AyuMessages::markInjectedAsDeleted(this);
''',
r'''		addToSharedMedia(added);
		AyuMessages::markInjectedAsDeleted(this);
		AyuMessages::saveServerSlice(this, sliceFromServer);
'''),

]),

("Telegram/SourceFiles/data/data_session.cpp", [
(r'''#include "ayu/ayu_settings.h"
#include "ayu/data/messages_storage.h"
''',
r'''#include "ayu/ayu_settings.h"
#include "ayu/data/chat_keeper.h"
#include "ayu/data/messages_storage.h"
'''),

(r'''		existing->applyEdition(HistoryMessageEdition(_session, data));
	});
	existing->history()->trackHiddenUnread(existing);
''',
r'''		existing->applyEdition(HistoryMessageEdition(_session, data));
	});
	existing->history()->trackHiddenUnread(existing);
	AyuMessages::saveEdited(existing);
'''),

(r'''void Session::processNonChannelMessagesDeleted(const QVector<MTPint> &data) {
	Tgw::ClearNonChannelStorage(_session, data);
''',
r'''void Session::processNonChannelMessagesDeleted(const QVector<MTPint> &data) {
	AyuMessages::markNotLoadedDeleted(_session, data);
	Tgw::ClearNonChannelStorage(_session, data);
'''),

]),

("Telegram/SourceFiles/data/data_histories.cpp", [
(r'''#include "ayu/ayu_worker.h"
#include "ayu/data/messages_storage.h"
''',
r'''#include "ayu/ayu_worker.h"
#include "ayu/data/chat_keeper.h"
#include "ayu/data/messages_storage.h"
'''),

(r'''		not_null<History*> history,
		const QVector<MTPint> &ids,
		bool revoke) {
	sendRequest(history, RequestType::Delete, [=](Fn<void()> finish) {
''',
r'''		not_null<History*> history,
		const QVector<MTPint> &ids,
		bool revoke) {
	AyuMessages::forgetOwnDeleted(history, ids);
	sendRequest(history, RequestType::Delete, [=](Fn<void()> finish) {
'''),

(r'''		MsgId deleteTillId,
		bool justClear,
		bool revoke) {
	sendRequest(history, RequestType::Delete, [=](Fn<void()> finish) {
''',
r'''		MsgId deleteTillId,
		bool justClear,
		bool revoke) {
	AyuMessages::forgetOwnDeletedChat(history);
	sendRequest(history, RequestType::Delete, [=](Fn<void()> finish) {
'''),

(r'''	TimeId minDate,
	TimeId maxDate,
	bool revoke) {
	sendRequest(history, RequestType::Delete, [=](Fn<void()> finish) {
''',
r'''	TimeId minDate,
	TimeId maxDate,
	bool revoke) {
	AyuMessages::forgetOwnDeletedPeriod(history, minDate, maxDate);
	sendRequest(history, RequestType::Delete, [=](Fn<void()> finish) {
'''),

]),

("Telegram/SourceFiles/main/main_session.cpp", [
(r'''#include "ayu/ayu_settings.h"
''',
r'''#include "ayu/ayu_settings.h"
#include "ayu/data/chat_keeper.h"
'''),

(r'''	InitializeBlockedPeers(this);
}
''',
r'''	InitializeBlockedPeers(this);
	AyuMessages::startChatKeeper(this);
}
'''),

]),

("Telegram/SourceFiles/ayu/ui/context_menu/context_menu.cpp", [
(r'''				AyuMessages::clearDeletedMessages(peer, topicId);
				for (const auto item : items) {
''',
r'''				// The last message of a restored chat may be not shown yet.
				const auto last = peer->owner().history(peer)->lastMessage();
				if (last
					&& !topicId
					&& last->isDeleted()
					&& !ranges::contains(items, not_null{ last })) {
					items.push_back(last);
				}
				AyuMessages::clearDeletedMessages(peer, topicId);
				for (const auto item : items) {
'''),

]),

("Telegram/SourceFiles/history/history_widget.cpp", [
(r'''		if (_firstLoadFromTheStart && !toMigrated) {
			_history->markLoadedAtTop();
		}
''',
r'''		if (_firstLoadFromTheStart && !toMigrated && !peer->isUser()) {
			// In private chats there may be deleted messages even before.
			_history->markLoadedAtTop();
		}
'''),

]),

]


# The previous versions of this script changed these files as well. Objects
# in the build cache are still made of them, so they should be built again.
REBUILD = [
    "Telegram/SourceFiles/ayu/data/ayu_database.cpp",
    "Telegram/SourceFiles/ayu/data/ayu_database.h",
    "Telegram/SourceFiles/ayu/utils/telegram_helpers.cpp",
]


def patched(name, edits):
    path = ROOT / name
    if not path.is_file():
        fail("file not found: " + name)
    text = path.read_text(encoding="utf-8")
    result = text
    for old, new in edits:
        if result.count(new) == 1:
            continue  # Already applied.
        if result.count(old) != 1:
            fail("the sources have changed, can't find this place in "
                 + name + ":\n" + ascii(old))
        result = result.replace(old, new)
    return path, text, result


def write(path, text):
    # Without a newline translation, so the file is the same everywhere.
    path.write_bytes(text.encode("utf-8"))


def main():
    # Check everything first, so the sources are never left half patched.
    changes = [patched(name, edits) for name, edits in PATCHES]
    count = 0
    for name, text in NEW_FILES.items():
        path = ROOT / name
        if path.is_file() and path.read_text(encoding="utf-8") == text:
            continue
        write(path, text)
        count += 1
    for path, before, after in changes:
        if before != after:
            write(path, after)
            count += 1
    for name in REBUILD:
        if (ROOT / name).is_file():
            os.utime(ROOT / name)
    print("keep_deleted_chats.py: OK, changed files: " + str(count))


main()
