"""Удалённые чаты и сообщения остаются в AyuGram Desktop.

Что меняется в программе:

- если собеседник удалил личный чат, этот чат остаётся в списке чатов и после
  перезапуска. Неважно, прочитан он или нет, текст там или фото;
- удалённые сообщения видны в самом окне чата, а не только в отдельном списке;
- сообщения сохраняются в фоне сразу при получении, поэтому программа
  не зависает при запуске.

Файл лежит в корне репозитория и сам запускается при сборке на GitHub
(шаг "Keep deleted chats"). Запускать его руками не нужно, повторный запуск
ничего не портит.

Сообщения хранятся на компьютере в файле tdata/ayu_kept.db, они зашифрованы
ключом аккаунта. Если вернуть прежний вариант этого файла, удалите кэш сборки
(на GitHub: Actions, Caches, записи "out-..."), иначе программа не соберётся.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCES = "Telegram/SourceFiles/"
BOM = b"\xef\xbb\xbf"

# Эти файлы меняли прежние варианты патча. Теперь они остаются исходными, но в
# кэше сборки лежат результаты, собранные из изменённых. Без новой отметки
# времени они не пересоберутся: программа не слинкуется или будет собрана с
# чужими правками.
REBUILD = [
    "ayu/data/ayu_database.cpp",
    "ayu/data/ayu_database.h",
    "ayu/data/deleted_media.cpp",
    "ayu/data/deleted_media.h",
    "ayu/data/messages_storage.h",
    "ayu/ui/context_menu/context_menu.cpp",
    "ayu/utils/telegram_helpers.cpp",
    "history/history_widget.cpp",
]


class TextFile:
    """Файл исходников. Переводы строк и BOM при записи остаются как были."""

    def __init__(self, name):
        self.name = name
        self.path = ROOT / name
        data = self.path.read_bytes()
        self.bom = data.startswith(BOM)
        text = data.decode("utf-8-sig")
        self.crlf = "\r\n" in text
        self.text = text.replace("\r\n", "\n")
        self.original = self.text

    def save(self):
        if self.text == self.original:
            return False
        write(self.path, self.text, self.crlf, self.bom)
        return True


def write(path, text, crlf, bom=False):
    if crlf:
        text = text.replace("\n", "\r\n")
    path.write_bytes((BOM if bom else b"") + text.encode("utf-8"))


def fail(lines):
    # Такие строки GitHub показывает на странице сборки.
    for line in lines:
        print("::error::keep_deleted_chats.py: " + line)
    sys.exit(1)


def apply():
    files = {}
    errors = []
    for name, title, old, new in EDITS:
        if name not in files:
            try:
                files[name] = TextFile(name)
            except FileNotFoundError:
                files[name] = None
                errors.append(f"нет файла {name}")
        file = files[name]
        if file is None or new in file.text:
            continue
        if file.text.count(old) == 1:
            file.text = file.text.replace(old, new)
        else:
            errors.append(f"{name}: не найдено место для правки ({title})")

    # Сначала проверяется всё, и только потом что-то записывается.
    if any(file and mark in file.original for file in files.values()
           for mark in ("RestoreKeptChats", "chat_keeper")):
        fail(["исходники уже изменены прежним вариантом патча. "
              "Верните их: git checkout -- Telegram"])
    if errors:
        fail(["патч не подходит к этой версии исходников AyuGram, "
              "ничего не изменено. Нужен обновлённый файл."] + errors)

    changed = sum(file.save() for file in files.values())
    crlf = files[SOURCES + "ayu/data/deleted_injector.h"].crlf
    added = 0
    for name, text in NEW_FILES.items():
        path = ROOT / SOURCES / name
        text = text.lstrip("\n")
        if path.exists() and TextFile(SOURCES + name).text == text:
            continue
        write(path, text, crlf)
        added += 1
    for name in REBUILD:
        path = ROOT / SOURCES / name
        if path.exists():
            os.utime(path)
    if changed or added:
        print(f"Готово: изменено файлов {changed}, добавлено {added}.")
    else:
        print("Всё уже было сделано раньше.")


# Правки существующих файлов: файл, что это, старый текст, новый текст.
# Старый текст должен встретиться в файле ровно один раз.
EDITS = [
("Telegram/CMakeLists.txt",
 "новые файлы в списке сборки",
r'''        ayu/data/deleted_injector.h
''',
r'''        ayu/data/deleted_injector.h
        ayu/data/kept_chats.cpp
        ayu/data/kept_chats.h
        ayu/data/kept_message.cpp
        ayu/data/kept_message.h
        ayu/data/kept_storage.cpp
        ayu/data/kept_storage.h
'''),

(SOURCES + "main/main_session.cpp",
 "подключение нового кода",
r'''#include "ayu/ayu_settings.h"
''',
r'''#include "ayu/ayu_settings.h"
#include "ayu/data/kept_chats.h"
'''),

(SOURCES + "main/main_session.cpp",
 "запуск вместе с аккаунтом",
r'''	Tgw::StartStorage(this);
''',
r'''	Tgw::StartStorage(this);
	AyuKept::Start(this);
'''),

(SOURCES + "history/history.cpp",
 "подключение нового кода",
r'''#include "ayu/data/deleted_injector.h"
''',
r'''#include "ayu/data/deleted_injector.h"
#include "ayu/data/kept_chats.h"
'''),

(SOURCES + "history/history.cpp",
 "сохранение каждого полученного сообщения",
r'''	const auto result = message.match([&](const auto &data) {
		return makeMessage(id, data, localFlags);
	});
''',
r'''	if (const auto was = AyuKept::BeforeHistoryClear(this, message)) {
		return was;
	}
	const auto result = message.match([&](const auto &data) {
		return makeMessage(id, data, localFlags);
	});
	if (peer->isUser() && result->isRegular()) {
		AyuKept::MessageReceived(&session(), message);
	}
'''),

(SOURCES + "history/history.cpp",
 "удалённые сообщения выше загруженных",
r'''			sliceMin,
			upper);
	}
''',
r'''			sliceMin,
			upper);
	} else {
		slice = AyuMessages::deletedSliceBefore(this);
	}
'''),

(SOURCES + "history/history.cpp",
 "последние удалённые сообщения в группах",
r'''void History::addOlderSlice(const QVector<MTPMessage> &sliceFromServer) {
''',
r'''void History::addOlderSlice(const QVector<MTPMessage> &sliceFromServer) {
	if (!peer->isUser() && !isEmpty() && loadedAtBottom()) {
		// Only the last message that is left on the server was added here,
		// but there could be newer messages that were deleted after that.
		const auto newer = createItems(AyuMessages::deletedSliceAfter(this));
		for (const auto &item : newer) {
			addItemToBlock(item);
		}
		addToSharedMedia(newer);
	}
'''),

(SOURCES + "history/history.cpp",
 "удалённые сообщения ниже загруженных",
r'''			existingMax ? (existingMax + 1) : sliceMin,
			sliceMax);
	}
''',
r'''			existingMax ? (existingMax + 1) : sliceMin,
			((!peer->isUser() && last && last->id <= sliceMax)
				? MsgId() // Including the ones after the last message.
				: sliceMax));
	} else {
		slice = AyuMessages::deletedSliceAfter(this);
	}
'''),

(SOURCES + "history/history.cpp",
 "последнее сообщение загруженной части",
r'''		const auto existingMax = isEmpty() ? MsgId() : maxMsgId();
''',
r'''		const auto existingMax = isEmpty() ? MsgId() : maxMsgId();
		const auto last = lastMessage();
'''),

(SOURCES + "history/history.cpp",
 "счётчик непрочитанных удалённого чата",
r'''	applyDialogFields(
		folder,
		data.vunread_count().v,
		data.vread_inbox_max_id().v,
''',
r'''	const auto unread = AyuKept::UnreadState(this, data);
	applyDialogFields(
		folder,
		unread.count,
		unread.readTill,
'''),

(SOURCES + "history/history.cpp",
 "сервер прислал чат для списка",
r'''			FiltersUnread::resolve(this);
		}
	}
}

void History::dialogEntryApplied() {
	if (!lastServerMessageKnown()) {
		setLastServerMessage(nullptr);
''',
r'''			FiltersUnread::resolve(this);
		}
	}
	AyuKept::DialogReceived(this, data.vtop_message().v);
}

void History::dialogEntryApplied() {
	if (!lastServerMessageKnown()) {
		applyDialogTopMessage(0);
'''),

(SOURCES + "history/history.cpp",
 "последнее сообщение удалённого чата",
r'''void History::applyDialogTopMessage(MsgId topMessageId) {
''',
r'''void History::applyDialogTopMessage(MsgId topMessageId) {
	topMessageId = AyuKept::LastMessageId(this, topMessageId);
'''),

(SOURCES + "history/history.cpp",
 "удалённые сообщения раньше первого загруженного",
r'''void History::markLoadedAtTop() {
	if (_loadedAtTop) {
''',
r'''void History::markLoadedAtTop() {
	if (_loadedAtTop || AyuKept::HasDeleted(this)) {
'''),

(SOURCES + "history/history.cpp",
 "удалённые сообщения не пропускаются",
r'''		if (max || (loadedAtTop() && loadedAtBottom())) {
''',
r'''		if ((max || (loadedAtTop() && loadedAtBottom()))
			&& !AyuKept::HasDeleted(this)) {
'''),

(SOURCES + "ayu/data/deleted_injector.h",
 "новые методы",
r'''class History;

namespace AyuMessages {
''',
r'''class History;
class AyuMessageBase;

namespace AyuMessages {

[[nodiscard]] MTPMessage buildDeletedMessage(
	not_null<History*> history,
	const AyuMessageBase &message);

// Everything on the server from that side was already loaded.
[[nodiscard]] QVector<MTPMessage> deletedSliceBefore(
	not_null<History*> history);
[[nodiscard]] QVector<MTPMessage> deletedSliceAfter(
	not_null<History*> history);
'''),

(SOURCES + "ayu/data/deleted_injector.cpp",
 "подключение нового кода",
r'''#include "ayu/data/deleted_media.h"
''',
r'''#include "ayu/data/deleted_media.h"
#include "ayu/data/kept_chats.h"
'''),

(SOURCES + "ayu/data/deleted_injector.cpp",
 "ограничения",
r'''constexpr auto kMaxInjectedPerSlice = 200;
''',
r'''constexpr auto kMaxInjectedPerSlice = 200;
constexpr auto kMaxInjectedBetween = 2000;
'''),

(SOURCES + "ayu/data/deleted_injector.cpp",
 "добавление удалённых сообщений в чат",
r'''}

QVector<MTPMessage> mergeDeletedIntoSlice(
''',
r'''[[nodiscard]] QVector<MTPMessage> AddDeleted(
		not_null<History*> history,
		const QVector<MTPMessage> &slice,
		MsgId minId,
		MsgId maxId,
		int limit) {
	auto present = std::vector<MsgId>();
	present.reserve(slice.size());
	for (const auto &message : slice) {
		present.push_back(IdFromMessage(message));
	}
	const auto deleted = AyuKept::DeletedBetween(
		history,
		std::move(present),
		minId,
		maxId,
		limit);
	if (deleted.empty()) {
		return slice;
	}
	auto result = slice;
	for (const auto &id : deleted) {
		// The message was already created, so only its id is used.
		result.push_back(MTP_messageEmpty(
			MTP_flags(0),
			MTP_int(int(id.bare)),
			MTPPeer()));
	}
	ranges::sort(result, ranges::greater(), [](const MTPMessage &message) {
		return IdFromMessage(message).bare;
	});
	return result;
}

}

MTPMessage buildDeletedMessage(
		not_null<History*> history,
		const AyuMessageBase &message) {
	return BuildMessage(history, message);
}

QVector<MTPMessage> deletedSliceBefore(not_null<History*> history) {
	const auto min = history->isEmpty() ? MsgId() : history->minMsgId();
	return AddDeleted(
		history,
		{},
		0,
		min ? (min - 1) : MsgId(),
		kMaxInjectedPerSlice);
}

QVector<MTPMessage> deletedSliceAfter(not_null<History*> history) {
	const auto max = history->isEmpty() ? MsgId() : history->maxMsgId();
	return AddDeleted(
		history,
		{},
		max ? (max + 1) : MsgId(),
		0,
		kMaxInjectedPerSlice);
}

QVector<MTPMessage> mergeDeletedIntoSlice(
'''),

(SOURCES + "ayu/data/deleted_injector.cpp",
 "общий способ добавления удалённых",
r'''	const auto &settings = AyuSettings::getInstance();
	if (!settings.saveDeletedMessages()
		|| !settings.restoreDeletedInChat()
		|| minId <= 0
		|| (maxId && maxId < minId)) {
		return slice;
	}
	const auto peer = history->peer;
	if (settings.isDeletedSavingExcluded(getDialogIdFromPeer(peer))) {
		return slice;
	}
	if (peer->isForum() || peer->isMonoforum()) {
		return slice;
	}

	auto present = base::flat_set<MsgId>();
	for (const auto &message : slice) {
		present.emplace(IdFromMessage(message));
	}
	const auto stored = getDeletedMessages(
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
	for (const auto &message : stored) {
		const auto id = MsgId(message.messageId);
		if (!present.emplace(id).second) {
			continue;
		} else if (history->owner().message(peer->id, id)) {
			continue;
		}
		result.push_back(BuildMessage(history, message));
		InjectedPending.emplace(FullMsgId(peer->id, id));
		++injected;
	}
	if (!injected) {
		return slice;
	}
	ranges::sort(result, ranges::greater(), [](const MTPMessage &message) {
		return IdFromMessage(message).bare;
	});
	return result;
}
''',
r'''	return (minId <= 0 || (maxId && maxId < minId))
		? slice
		: AddDeleted(history, slice, minId, maxId, kMaxInjectedBetween);
}
'''),

(SOURCES + "apiwrap.cpp",
 "подключение нового кода",
r'''#include "ayu/ayu_worker.h"
''',
r'''#include "ayu/ayu_worker.h"
#include "ayu/data/kept_chats.h"
'''),

(SOURCES + "apiwrap.cpp",
 "удалённые сообщения в окне чата",
r'''	histories.sendRequest(history, requestType, [=](Fn<void()> finish) {
		return request(
			std::move(prepared)
		).done([=](const Api::HistoryRequestResult &result) {
			_historyRequests.remove(key);
			auto parsed = Api::ParseHistoryResult(
				peer,
				messageId,
				slice,
				result);
			history->messages().addSlice(
				std::move(parsed.messageIds),
				parsed.noSkipRange,
				parsed.fullCount);
			finish();
		}).fail([=](const MTP::Error &error) {
			_historyRequests.remove(key);
''',
r'''	histories.sendRequest(history, requestType, [=](Fn<void()> finish) {
		const auto apply = [=](Api::SearchResult &&parsed) {
			_historyRequests.remove(key);
			history->messages().addSlice(
				std::move(parsed.messageIds),
				parsed.noSkipRange,
				parsed.fullCount);
			finish();
		};
		return request(
			std::move(prepared)
		).done([=](const Api::HistoryRequestResult &result) {
			AyuKept::MergeDeleted(
				history,
				messageId,
				slice,
				Api::ParseHistoryResult(peer, messageId, slice, result),
				apply);
		}).fail([=](const MTP::Error &error) {
			if (peer->isUser()
				&& error.code() == 400
				&& AyuKept::HasDeleted(history)) {
				AyuKept::MergeDeletedOnFail(
					history,
					messageId,
					slice,
					apply);
				return;
			}
			_historyRequests.remove(key);
'''),

(SOURCES + "apiwrap.cpp",
 "чат удалён самим пользователем",
r'''	if (!justClear) {
		_session->data().deleteConversationLocally(peer);
''',
r'''	AyuKept::HistoryRemoved(peer);
	if (!justClear) {
		_session->data().deleteConversationLocally(peer);
'''),

(SOURCES + "data/data_session.cpp",
 "подключение нового кода",
r'''#include "ayu/data/messages_storage.h"
''',
r'''#include "ayu/data/kept_chats.h"
#include "ayu/data/messages_storage.h"
'''),

(SOURCES + "data/data_session.cpp",
 "сообщения удалены собеседником",
r'''	Tgw::ClearNonChannelStorage(_session, data);
''',
r'''	Tgw::ClearNonChannelStorage(_session, data);
	const auto guard = gsl::finally([&] {
		AyuKept::MessagesDeleted(_session, data);
	});
'''),

(SOURCES + "data/data_session.cpp",
 "сообщение изменено",
r'''void Session::updateEditedMessage(const MTPMessage &data) {
''',
r'''void Session::updateEditedMessage(const MTPMessage &data) {
	if (AyuKept::ApplyHistoryClear(_session, data)) {
		return;
	}
	AyuKept::MessageReceived(_session, data);

'''),

(SOURCES + "data/data_session.cpp",
 "сообщение, которое уже есть",
r'''			if ((type == NewMessageType::Unread)
				&& updateExistingMessage(data)) {
				continue;
''',
r'''			if ((type == NewMessageType::Unread)
				&& updateExistingMessage(data)) {
				AyuKept::MessageReceived(_session, message);
				continue;
'''),

(SOURCES + "api/api_updates.cpp",
 "подключение нового кода",
r'''#include "ayu/ayu_worker.h"
''',
r'''#include "ayu/ayu_worker.h"
#include "ayu/data/kept_chats.h"
'''),

(SOURCES + "api/api_updates.cpp",
 "новое сообщение",
r'''		const auto &d = update.c_updateNewMessage();
		auto needToAdd = true;
''',
r'''		const auto &d = update.c_updateNewMessage();
		auto needToAdd = true;
		AyuKept::MessageReceived(_session, d.vmessage());
'''),

(SOURCES + "api/api_updates.cpp",
 "сообщение отправлено",
r'''				item->applySentMessage(sent.text, d, wasAlready);
''',
r'''				item->applySentMessage(sent.text, d, wasAlready);
				AyuKept::MessageSent(item, d);
'''),

(SOURCES + "data/data_histories.cpp",
 "подключение нового кода",
r'''#include "ayu/data/messages_storage.h"
''',
r'''#include "ayu/data/kept_chats.h"
#include "ayu/data/messages_storage.h"
'''),

(SOURCES + "data/data_histories.cpp",
 "сообщения удалены пользователем по датам",
r'''	history->destroyMessagesByDates(minDate, maxDate);
''',
r'''	AyuKept::DatesRemoved(history, minDate, maxDate);
	history->destroyMessagesByDates(minDate, maxDate);
'''),

(SOURCES + "data/data_histories.cpp",
 "сообщения удалены пользователем",
r'''			remove.push_back(item);
			if (item->isDeleted()) {
''',
r'''			remove.push_back(item);
			AyuKept::MessageRemoved(item);
			if (item->isDeleted()) {
'''),

(SOURCES + "ayu/data/messages_storage.cpp",
 "подключение нового кода",
r'''#include "ayu/data/deleted_media.h"
''',
r'''#include "ayu/data/deleted_media.h"
#include "ayu/data/kept_chats.h"
'''),

(SOURCES + "ayu/data/messages_storage.cpp",
 "пользователь очистил список удалённых",
r'''void clearDeletedMessages(not_null<PeerData*> peer, ID topicId) {
''',
r'''void clearDeletedMessages(not_null<PeerData*> peer, ID topicId) {
	if (topicId == 0) {
		AyuKept::DeletedCleared(peer);
	}
'''),

(SOURCES + "history/history_widget.cpp",
 "подключение нового кода",
r'''#include "ayu/ayu_settings.h"
#include "ayu/features/filters/filters_cache_controller.h"
''',
r'''#include "ayu/ayu_settings.h"
#include "ayu/data/kept_chats.h"
#include "ayu/features/filters/filters_cache_controller.h"
'''),

(SOURCES + "history/history_widget.cpp",
 "чат, которого уже нет на сервере",
r'''void HistoryWidget::messagesFailed(const MTP::Error &error, int requestId) {
''',
r'''void HistoryWidget::messagesFailed(const MTP::Error &error, int requestId) {
	if (error.code() == 400
		&& _history
		&& _history->peer->isUser()
		&& AyuKept::HasDeleted(_history)) {
		// There is no such chat on the server, show what was saved.
		messagesReceived(
			_history->peer,
			MTP_messages_messages(
				MTP_vector<MTPMessage>(),
				MTP_vector<MTPForumTopic>(),
				MTP_vector<MTPChat>(),
				MTP_vector<MTPUser>()),
			requestId);
		return;
	}
'''),

]


# Новые файлы целиком.
NEW_FILES = {
"ayu/data/kept_chats.h": r'''
// This is the source code of AyuGram for Desktop.
//
// We do not and cannot prevent the use of our code,
// but be respectful and credit the original author.
//
// Copyright @Radolyn, 2026
#pragma once

class History;
class HistoryItem;
class PeerData;

namespace Api {
struct SearchResult;
} // namespace Api

namespace Data {
enum class LoadDirection : char;
} // namespace Data

namespace Main {
class Session;
} // namespace Main

// Private chats and messages stay in the application after they're deleted
// by the other side: the chat stays in the chats list after a restart and
// the messages are shown in the chat itself.
//
// All of the disk work is done in background, see kept_storage.h.
namespace AyuKept {

void Start(not_null<Main::Session*> session);

// Everything received from the server.
void MessageReceived(
	not_null<Main::Session*> session,
	const MTPMessage &message);
void MessageSent(
	not_null<HistoryItem*> item,
	const MTPDupdateShortSentMessage &data);
void DialogReceived(not_null<History*> history, MsgId topMessageId);

// Called after the messages in memory were already marked as deleted.
void MessagesDeleted(
	not_null<Main::Session*> session,
	const QVector<MTPint> &ids);

// Returns the last deleted message if it is newer than the one on the server.
[[nodiscard]] MsgId LastMessageId(
	not_null<History*> history,
	MsgId serverMessageId);

// The server doesn't know about unread messages in the deleted chat.
struct Unread {
	int count = 0;
	MsgId readTill = 0;
};
[[nodiscard]] Unread UnreadState(
	not_null<History*> history,
	const MTPDdialog &data);

// The other side can also clear the history, then the last message in it is
// replaced by an empty one with the same id. We show what was there before.
[[nodiscard]] HistoryItem *BeforeHistoryClear(
	not_null<History*> history,
	const MTPMessage &message); // Returns nullptr for all other messages.
[[nodiscard]] bool ApplyHistoryClear(
	not_null<Main::Session*> session,
	const MTPMessage &message); // Returns false for all other messages.

// Without this the list of messages could be filled from the memory only.
[[nodiscard]] bool HasDeleted(not_null<History*> history);

// Adds deleted messages to the part of the chat received from the server.
void MergeDeleted(
	not_null<History*> history,
	MsgId aroundId,
	Data::LoadDirection direction,
	Api::SearchResult &&result,
	Fn<void(Api::SearchResult&&)> done);

// The same thing if the server has refused to return this chat.
void MergeDeletedOnFail(
	not_null<History*> history,
	MsgId aroundId,
	Data::LoadDirection direction,
	Fn<void(Api::SearchResult&&)> done);

// The same thing for the old chat view, it needs all messages right away.
// Creates them and returns the ones that aren't shown yet. Zero means that
// there is no limit from that side, in this case not all are returned.
[[nodiscard]] std::vector<MsgId> DeletedBetween(
	not_null<History*> history,
	std::vector<MsgId> present,
	MsgId from,
	MsgId till,
	int limit);

// Something was removed by the user in this application.
void MessageRemoved(not_null<HistoryItem*> item);
void DatesRemoved(
	not_null<History*> history,
	TimeId minDate,
	TimeId maxDate);
void HistoryRemoved(not_null<PeerData*> peer);
void DeletedCleared(not_null<PeerData*> peer); // Call it before clearing.

} // namespace AyuKept
''',

"ayu/data/kept_chats.cpp": r'''
// This is the source code of AyuGram for Desktop.
//
// We do not and cannot prevent the use of our code,
// but be respectful and credit the original author.
//
// Copyright @Radolyn, 2026
#include "ayu/data/kept_chats.h"

#include "apiwrap.h"
#include "ayu/ayu_settings.h"
#include "ayu/data/deleted_injector.h"
#include "ayu/data/deleted_media.h"
#include "ayu/data/kept_message.h"
#include "ayu/data/kept_storage.h"
#include "ayu/data/messages_storage.h"
#include "ayu/utils/telegram_helpers.h"
#include "base/call_delayed.h"
#include "base/timer.h"
#include "base/unixtime.h"
#include "base/weak_ptr.h"
#include "core/file_location.h"
#include "data/data_auto_download.h"
#include "data/data_changes.h"
#include "data/data_document.h"
#include "data/data_file_origin.h"
#include "data/data_folder.h"
#include "data/data_histories.h"
#include "data/data_media_types.h"
#include "data/data_messages.h"
#include "data/data_photo.h"
#include "data/data_search_controller.h"
#include "data/data_session.h"
#include "data/data_user.h"
#include "history/history.h"
#include "history/history_item.h"
#include "history/history_item_components.h"
#include "main/main_session.h"
#include "main/main_session_settings.h"
#include "mtproto/sender.h"
#include "settings.h"
#include "storage/cache/storage_cache_database.h"
#include "storage/file_download.h"
#include "storage/storage_account.h"

#include <QtCore/QFile>
#include <QtCore/QFileInfo>

#include <atomic>
#include <deque>
#include <map>
#include <unordered_set>

namespace AyuKept {
namespace {

// The main thread is never busy with our work longer than this.
constexpr auto kPerformDuration = crl::time(8);
constexpr auto kPerformPause = crl::time(10);

// Opening a chat never waits for our long work longer than this.
constexpr auto kPartDuration = crl::time(50);

constexpr auto kMergeLimit = 100;

constexpr auto kRestoreTimeout = crl::time(3000);
constexpr auto kReconcileDelay = crl::time(2000);
constexpr auto kReconcileAllDelay = crl::time(20000);

constexpr auto kVerifyDelay = crl::time(2500);
constexpr auto kVerifyPause = crl::time(1000);
constexpr auto kVerifyLimit = 100;
constexpr auto kUnknownDelay = crl::time(3000);

constexpr auto kExportDelay = crl::time(500);
constexpr auto kExportLimit = 50;

constexpr auto kSaveReadDelay = crl::time(1000);

constexpr auto kPreloadDelay = crl::time(10000);
constexpr auto kPreloadPause = crl::time(3000);
constexpr auto kPreloadUnreadPause = crl::time(1000);
constexpr auto kPreloadCheckAgain = crl::time(60000);
constexpr auto kPreloadFloodPause = crl::time(600000);
constexpr auto kPreloadLimit = 100;
constexpr auto kPreloadPages = 5;
constexpr auto kPreloadDialogs = 200;

constexpr auto kMediaRetryDelay = crl::time(10000);
constexpr auto kMediaRetries = 3;
constexpr auto kMediaRetryLimit = 200;

constexpr auto kPruneDelay = crl::time(60000);
constexpr auto kPrunePause = crl::time(500);
constexpr auto kPruneLimit = 200;
constexpr auto kKeepMessages = int64(200'000);

struct Shared {
	crl::queue queue;
	std::unique_ptr<Database> database; // Used only on the queue.
};

[[nodiscard]] Shared &Global() {
	static const auto Result = new Shared(); // Is never destroyed.
	return *Result;
}

[[nodiscard]] Database &OpenedDatabase() {
	auto &database = Global().database;
	if (!database) {
		database = std::make_unique<Database>(
			cWorkingDir() + u"tdata/ayu_kept.db"_q,
			u"./tdata/ayudata.db"_q);
	}
	return *database;
}

// A deleted message that should be shown in the chat.
struct Found {
	int64 dialog = 0;
	int64 id = 0;
	std::optional<MTPMessage> message; // Saved by us.
	std::optional<AyuMessageBase> stored; // Saved by AyuGram.
	QString file; // A copy of the photo or file saved by AyuGram.
};

struct FoundList {
	std::vector<Found> list;
	std::vector<Peer> peers;
};

[[nodiscard]] bool Enabled() {
	const auto &settings = AyuSettings::getInstance();
	return settings.saveDeletedMessages() && settings.restoreDeletedInChat();
}

[[nodiscard]] bool Tracked(not_null<PeerData*> peer) {
	const auto user = peer->asUser();
	if (!user || user->isSelf() || !Enabled()) {
		return false;
	}
	const auto &settings = AyuSettings::getInstance();
	return (!user->isBot() || settings.saveForBots())
		&& !settings.isDeletedSavingExcluded(getDialogIdFromPeer(peer));
}

[[nodiscard]] bool Mergeable(not_null<PeerData*> peer) {
	return Enabled()
		&& !peer->isForum()
		&& !peer->isMonoforum()
		&& !AyuSettings::getInstance().isDeletedSavingExcluded(
			getDialogIdFromPeer(peer));
}

[[nodiscard]] int64 DialogId(not_null<PeerData*> peer) {
	return int64(getDialogIdFromPeer(peer));
}

[[nodiscard]] PeerId DialogPeerId(int64 dialog) {
	return peerFromUser(UserId(BareId(dialog)));
}

[[nodiscard]] std::vector<int64> SortedIds(const std::vector<MsgId> &list) {
	auto result = std::vector<int64>();
	result.reserve(list.size());
	for (const auto &id : list) {
		result.push_back(id.bare);
	}
	ranges::sort(result);
	return result;
}

// These methods work on the queue.

[[nodiscard]] std::vector<Peer> LoadPeers(
		Database &database,
		const Account &account,
		const base::flat_set<PeerId> &ids) {
	auto result = std::vector<Peer>();
	result.reserve(ids.size());
	for (const auto &id : ids) {
		auto peer = Peer{ .id = PackPeerId(id) };
		peer.data = database.peer(account, peer.id);
		if (!peer.data.isEmpty()) {
			result.push_back(std::move(peer));
		}
	}
	return result;
}

// Does something on the queue until it returns false.
void RunByParts(
		std::shared_ptr<std::atomic<bool>> stopped,
		Fn<bool(Database&, crl::time till)> part) {
	Global().queue.async([=] {
		if (!*stopped
			&& part(OpenedDatabase(), crl::now() + kPartDuration)) {
			RunByParts(stopped, part);
		}
	});
}

[[nodiscard]] std::optional<LastDeleted> LoadLast(
		Database &database,
		const Account &account,
		int64 dialog) {
	auto result = database.lastDeleted(account, dialog);
	if (result && !UnpackMessage(dialog, result->id, result->data)) {
		auto list = database.storedMessages(account, dialog, { result->id });
		if (!list.empty()) {
			result->stored = std::make_shared<AyuMessageBase>(
				std::move(list.front()));
		}
	}
	return result;
}

[[nodiscard]] QString SavedMediaPath(const AyuMessageBase &stored) {
	const auto relative = QString::fromStdString(stored.mediaPath);
	if (relative.isEmpty() || relative == u"/"_q) {
		return QString();
	}
	const auto path = QFileInfo(relative).isAbsolute()
		? relative
		: (AyuMessages::mediaRootPath() + relative);
	return QFile::exists(path) ? path : QString();
}

[[nodiscard]] FoundList LoadMessages(
		Database &database,
		const Account &account,
		int64 dialog,
		const std::vector<int64> &ids) {
	auto result = FoundList();
	if (ids.empty()) {
		return result;
	}
	const auto from = ids.front();
	const auto till = ids.back();

	auto saved = std::map<int64, QByteArray>();
	if (dialog > 0) {
		for (auto &row : database.deletedMessages(
				account,
				dialog,
				from,
				till)) {
			saved.emplace(row.id, std::move(row.data));
		}
	}
	auto stored = std::map<int64, AyuMessageBase>();
	for (auto &row : database.storedMessages(account, dialog, ids)) {
		stored.emplace(row.messageId, std::move(row));
	}

	auto peers = base::flat_set<PeerId>();
	result.list.reserve(ids.size());
	for (const auto id : ids) {
		auto found = Found{ .dialog = dialog, .id = id };
		if (const auto i = saved.find(id); i != end(saved)) {
			found.message = UnpackMessage(dialog, id, i->second);
		}
		if (const auto i = stored.find(id); i != end(stored)) {
			if (found.message) {
				found.file = SavedMediaPath(i->second);
			} else {
				found.stored = std::move(i->second);
			}
		}
		if (found.message) {
			CollectPeers(*found.message, peers);
		} else if (!found.stored) {
			continue;
		}
		result.list.push_back(std::move(found));
	}
	result.peers = LoadPeers(database, account, peers);
	return result;
}

class Keeper final : public base::has_weak_ptr {
public:
	explicit Keeper(not_null<Main::Session*> session);
	~Keeper();

	void received(const MTPMessage &message);
	void sent(
		not_null<HistoryItem*> item,
		const MTPDupdateShortSentMessage &data);
	void dialogReceived(not_null<History*> history, MsgId topMessageId);
	void deleted(const QVector<MTPint> &ids);

	[[nodiscard]] MsgId lastMessageId(
		not_null<History*> history,
		MsgId serverMessageId);
	[[nodiscard]] Unread unreadState(
		not_null<History*> history,
		const MTPDdialog &data);
	[[nodiscard]] HistoryItem *beforeHistoryClear(
		not_null<History*> history,
		const MTPMessage &message);
	[[nodiscard]] bool applyHistoryClear(const MTPMessage &message);
	[[nodiscard]] bool hasDeleted(not_null<History*> history) const;
	void merge(
		not_null<History*> history,
		MsgId aroundId,
		Data::LoadDirection direction,
		bool replied,
		Api::SearchResult &&result,
		Fn<void(Api::SearchResult&&)> done);
	[[nodiscard]] std::vector<MsgId> deletedBetween(
		not_null<History*> history,
		const std::vector<MsgId> &present,
		MsgId from,
		MsgId till,
		int limit);

	void messageRemoved(not_null<HistoryItem*> item);
	void datesRemoved(
		not_null<History*> history,
		TimeId minDate,
		TimeId maxDate);
	void historyRemoved(not_null<PeerData*> peer);
	void deletedCleared(not_null<PeerData*> peer);

private:
	struct MediaRetry {
		FullMsgId id;
		int64 dialog = 0;
		int left = 0;
	};

	template <typename Callback>
	void async(Callback &&callback);
	void perform(int count, Fn<void(int)> step, Fn<void()> done, int from = 0);

	void load();
	void loaded(
		std::vector<Dialog> &&dialogs,
		std::vector<LastDeleted> &&last);
	void trackChanges();
	void scheduleFlush();
	void flush();
	void saveReadTill();
	void processReceived();

	void restoreKept();
	void restore(std::vector<int64> dialogs);
	void restoreOne(int64 dialog);
	void refresh(std::vector<int64> dialogs);
	void applyLast(int64 dialog);
	[[nodiscard]] int64 aliveTop(int64 dialog, int64 top) const;
	HistoryItem *resolveLast(
		not_null<History*> history,
		const LastDeleted &last);

	void reconcile();
	void verifyLater(int64 dialog);
	void verify(std::vector<int64> dialogs);
	void sendVerify();
	void requestVerify(const std::vector<int64> &batch);
	void finishVerify();
	void checkUnknown();
	void applyVerified(
		const std::vector<int64> &batch,
		int64 sureTill,
		const MTPmessages_PeerDialogs &result);
	void chatIsGone(int64 dialog, int64 sureTill);
	void chatIsAlive(int64 dialog, int64 top, int64 sureTill);

	void checkReturned(
		not_null<History*> history,
		const std::vector<int64> &ids);
	void applyPeer(const Peer &peer);
	void applyPeers(const std::vector<Peer> &peers);
	HistoryItem *add(not_null<History*> history, const Found &found);
	void attachSavedMedia(not_null<HistoryItem*> item, const QString &path);
	void restorePhoto(
		not_null<HistoryItem*> item,
		not_null<PhotoData*> photo,
		const QString &path);

	void scheduleExport();
	void exportDeleted();
	void exportList(FoundList &&found, bool more);
	void exportOne(not_null<HistoryItem*> item);

	void preloadNext();
	void preload(int64 dialog, MsgId offsetId, int pagesLeft);
	void preloadFinish(int64 dialog);
	void loadMedia(not_null<HistoryItem*> item);
	void checkMediaLater(not_null<HistoryItem*> item);
	void retryMedia();
	void prune();

	const not_null<Main::Session*> _session;
	const Account _account;
	MTP::Sender _api;

	bool _ready = false;
	bool _restored = false;
	bool _injecting = false;
	int _removedCount = 0;
	int64 _maxKnownId = 0;
	int64 _pruneLeft = 0;

	std::map<int64, Dialog> _dialogs;
	std::map<int64, LastDeleted> _lastDeleted;
	base::flat_set<int64> _refreshed; // While we were loading everything.
	std::map<int64, int64> _received; // Top messages on the server.
	base::flat_set<int64> _receivedToProcess;
	std::map<int64, int64> _cleared; // See IsHistoryClear().
	std::unordered_set<int64> _deletedNow; // Reported by the server.
	bool _receivedScheduled = false;

	std::map<int64, base::flat_set<int64>> _newUnread;
	std::vector<std::pair<int64, MTPMessage>> _pending;
	base::flat_set<not_null<PeerData*>> _savedPeers;
	base::flat_set<not_null<PeerData*>> _peersToSave;
	std::map<int64, std::vector<int64>> _toForget;
	std::map<int64, int64> _readTillToSave;
	base::flat_set<int64> _synced;
	bool _flushScheduled = false;

	std::deque<std::vector<int64>> _verifyBatches;
	base::flat_set<int64> _toVerify;
	base::flat_set<int64> _unknown; // The server can't be asked about them.
	bool _verifying = false;
	bool _reconciledFirst = false;
	bool _reconciledAll = false;

	base::flat_set<PhotoId> _restoredPhotos;
	base::flat_set<int64> _preloadTried;
	bool _exporting = false;
	std::vector<MediaRetry> _mediaRetries;

	const std::shared_ptr<std::atomic<bool>> _stopped;

	base::Timer _restoreTimer;
	base::Timer _reconcileTimer;
	base::Timer _verifyTimer;
	base::Timer _unknownTimer;
	base::Timer _saveReadTimer;
	base::Timer _exportTimer;
	base::Timer _preloadTimer;
	base::Timer _mediaTimer;
	base::Timer _pruneTimer;

	rpl::lifetime _lifetime;

};

using Keepers = base::flat_map<
	not_null<Main::Session*>,
	std::unique_ptr<Keeper>>;

[[nodiscard]] Keepers &AllKeepers() {
	static auto Result = Keepers();
	return Result;
}

int KeepersCount = 0;

[[nodiscard]] Keeper *Lookup(not_null<Main::Session*> session) {
	const auto &keepers = AllKeepers();
	const auto i = keepers.find(session);
	return (i != end(keepers)) ? i->second.get() : nullptr;
}

[[nodiscard]] Keeper *Lookup(not_null<History*> history) {
	return Lookup(&history->session());
}

Keeper::Keeper(not_null<Main::Session*> session)
: _session(session)
, _account({
	.id = int64(session->uniqueId()),
	.userId = int64(session->userId().bare & PeerId::kChatTypeMask),
	.started = int64(base::unixtime::now()),
	.key = session->local().cacheKey(),
})
, _api(&session->mtp())
, _stopped(std::make_shared<std::atomic<bool>>(false))
, _restoreTimer([=] { restoreKept(); })
, _reconcileTimer([=] { reconcile(); })
, _verifyTimer([=] {
	if (!_ready) {
		_verifyTimer.callOnce(kVerifyDelay);
		return;
	}
	const auto list = base::take(_toVerify);
	verify({ begin(list), end(list) });
})
, _unknownTimer([=] { checkUnknown(); })
, _saveReadTimer([=] { saveReadTill(); })
, _exportTimer([=] { exportDeleted(); })
, _preloadTimer([=] { preloadNext(); })
, _mediaTimer([=] { retryMedia(); })
, _pruneTimer([=] { prune(); }) {
	++KeepersCount;

	async([](Database &database, const Account &account) {
		database.prepare(account);
		if (!database.legacyImported(account)) {
			auto peers = std::vector<Peer>();
			for (const auto &peer : database.legacyPeers(account)) {
				peers.push_back(PackPeer(peer));
			}
			for (const auto &peer : ReadLegacyPeers(account.userId)) {
				peers.push_back(PackPeer(peer));
			}
			database.importLegacy(account, peers);
		}
	});
	load();
	trackChanges();
}

Keeper::~Keeper() {
	*_stopped = true;
	_lifetime.destroy();
	_peersToSave.clear(); // They could be already destroyed.
	flush();
	saveReadTill();
	const auto last = (--KeepersCount == 0);
	Global().queue.sync([=] {
		if (last) {
			Global().database = nullptr;
		}
	});
}

template <typename Callback>
void Keeper::async(Callback &&callback) {
	Global().queue.async([
		account = _account,
		callback = std::forward<Callback>(callback)
	]() mutable {
		callback(OpenedDatabase(), account);
	});
}

void Keeper::perform(
		int count,
		Fn<void(int)> step,
		Fn<void()> done,
		int from) {
	const auto till = crl::now() + kPerformDuration;
	for (auto i = from; i != count; ++i) {
		if (i != from && crl::now() >= till) {
			base::call_delayed(kPerformPause, this, [=] {
				perform(count, step, done, i);
			});
			return;
		}
		step(i);
	}
	if (done) {
		done();
	}
}

void Keeper::load() {
	struct Loading {
		std::vector<Dialog> dialogs;
		std::optional<std::vector<int64>> ids;
		std::vector<LastDeleted> last;
		int index = 0;
	};
	const auto state = std::make_shared<Loading>();
	const auto removedCount = _removedCount;
	const auto weak = base::make_weak(this);
	RunByParts(_stopped, [=, account = _account](
			Database &database,
			crl::time till) {
		if (!state->ids) {
			state->dialogs = database.dialogs(account);
			state->ids = database.dialogsWithDeleted(account);
		}
		const auto &ids = *state->ids;
		while (state->index != int(ids.size())) {
			if (crl::now() >= till) {
				return true;
			}
			const auto dialog = ids[state->index++];
			if (auto last = LoadLast(database, account, dialog)) {
				state->last.push_back(std::move(*last));
			}
		}
		crl::on_main(weak, [=] {
			if (_removedCount != removedCount) {
				load(); // Don't restore what was just removed by the user.
			} else {
				loaded(std::move(state->dialogs), std::move(state->last));
			}
		});
		return false;
	});
}

void Keeper::trackChanges() {
	using namespace rpl::mappers;

	_session->changes().historyUpdates(
		Data::HistoryUpdate::Flag::UnreadView
	) | rpl::on_next([=](const Data::HistoryUpdate &update) {
		const auto history = update.history;
		if (!history->peer->isUser() || !Tracked(history->peer)) {
			return;
		}
		const auto dialog = DialogId(history->peer);
		const auto till = int64(history->inboxReadTillId().bare);
		const auto i = _dialogs.find(dialog);
		if (i != end(_dialogs) && i->second.readTill < till) {
			i->second.readTill = till;
			_readTillToSave[dialog] = till;
			if (!_saveReadTimer.isActive()) {
				_saveReadTimer.callOnce(kSaveReadDelay);
			}
		}
	}, _lifetime);

	using Flag = Data::PeerUpdate::Flag;
	_session->changes().peerUpdates(
		Flag::Name | Flag::Username | Flag::Photo | Flag::IsContact
	) | rpl::on_next([=](const Data::PeerUpdate &update) {
		if (_savedPeers.contains(update.peer) && update.peer->isLoaded()) {
			_peersToSave.emplace(update.peer);
			scheduleFlush();
		}
	}, _lifetime);

	_session->data().newItemAdded(
	) | rpl::on_next([=](not_null<HistoryItem*> item) {
		loadMedia(item);
	}, _lifetime);

	_session->data().chatsListLoadedEvents(
	) | rpl::filter(
		_1 == nullptr
	) | rpl::on_next([=] {
		if (_reconciledFirst && !_reconciledAll) {
			_reconcileTimer.callOnce(kReconcileDelay);
		}
	}, _lifetime);
}

void Keeper::loaded(
		std::vector<Dialog> &&dialogs,
		std::vector<LastDeleted> &&last) {
	for (auto &dialog : dialogs) {
		auto &entry = _dialogs[dialog.id];
		dialog.last = std::max(dialog.last, entry.last);
		dialog.readTill = std::max(dialog.readTill, entry.readTill);
		entry = dialog;
	}
	const auto refreshed = base::take(_refreshed);
	for (auto &entry : last) {
		if (refreshed.contains(entry.dialog)) {
			continue; // We already have something newer.
		}
		auto &dialog = _dialogs[entry.dialog];
		if (!dialog.id) {
			// AyuGram has saved this one without us, for example while
			// another version was used. It isn't known what was read.
			dialog.id = entry.dialog;
			dialog.last = std::max(dialog.last, entry.id);
			dialog.readTill = std::max(dialog.readTill, entry.id);
		}
		auto &existing = _lastDeleted[entry.dialog];
		if (existing.id < entry.id) {
			existing = std::move(entry);
		}
	}
	_ready = true;
	if (_receivedScheduled) {
		// The chats list was received before we've finished loading.
		processReceived();
	} else {
		_restoreTimer.callOnce(kRestoreTimeout);
	}
	_pruneTimer.callOnce(kPruneDelay);
	scheduleExport();
}

void Keeper::received(const MTPMessage &message) {
	if (_injecting) {
		return;
	}
	const auto peerId = PeerFromMessage(message);
	const auto id = IdFromMessage(message);
	if (!peerIsUser(peerId) || !IsServerMsgId(id)) {
		return;
	}
	const auto owner = &_session->data();
	const auto user = owner->userLoaded(peerToUser(peerId));
	if (!user || !Tracked(user)) {
		return;
	}
	const auto dialog = DialogId(user);
	_maxKnownId = std::max(_maxKnownId, int64(id.bare));
	if (IsHistoryClear(message)) {
		_cleared[dialog] = int64(id.bare);
		return; // Don't replace the message that was there before.
	} else if (_deletedNow.contains(int64(id.bare))) {
		return; // It was requested before the deletion.
	}

	auto &entry = _dialogs[dialog];
	entry.id = dialog;
	entry.last = std::max(entry.last, int64(id.bare));

	message.match([](const MTPDmessageEmpty &) {
	}, [&](const auto &data) {
		if (!data.is_out() && data.vdate().v >= _account.started) {
			const auto history = owner->historyLoaded(user);
			if (!history || !history->unreadCountKnown()) {
				// The chat could be deleted before we know this count.
				_newUnread[dialog].emplace(int64(id.bare));
			}
		}
	});

	if (!_pending.empty()
		&& _pending.back().first == dialog
		&& IdFromMessage(_pending.back().second) == id) {
		_pending.back().second = message;
		return;
	}
	_pending.emplace_back(dialog, message);
	auto peers = base::flat_set<PeerId>();
	CollectPeers(message, peers);
	peers.remove(_session->userPeerId());
	for (const auto &id : peers) {
		if (const auto peer = owner->peerLoaded(id)) {
			if (_savedPeers.emplace(peer).second) {
				_peersToSave.emplace(peer);
			}
		}
	}
	scheduleFlush();
}

void Keeper::sent(
		not_null<HistoryItem*> item,
		const MTPDupdateShortSentMessage &data) {
	const auto peer = item->history()->peer;
	if (!peer->isUser() || !item->isRegular() || !Tracked(peer)) {
		return;
	}
	using Flag = MTPDmessage::Flag;
	const auto media = data.vmedia();
	const auto entities = data.ventities();
	const auto period = data.vttl_period();
	const auto replyTo = item->replyToId();
	const auto reply = IsServerMsgId(replyTo);
	const auto flags = Flag::f_out
		| Flag::f_from_id
		| (reply ? Flag::f_reply_to : Flag(0))
		| (media ? Flag::f_media : Flag(0))
		| (entities ? Flag::f_entities : Flag(0))
		| (period ? Flag::f_ttl_period : Flag(0));
	received(MTP_message(
		MTP_flags(flags),
		data.vid(),
		peerToMTP(_session->userPeerId()),
		MTPint(), // from_boosts_applied
		MTPstring(), // from_rank
		peerToMTP(peer->id),
		MTPPeer(), // saved_peer_id
		MTPMessageFwdHeader(),
		MTPlong(), // via_bot_id
		MTPlong(), // via_business_bot_id
		MTPPeer(), // guestchat_via_from
		(reply
			? MTP_messageReplyHeader(
				MTP_flags(MTPDmessageReplyHeader::Flag::f_reply_to_msg_id),
				MTP_int(int(replyTo.bare)),
				MTPPeer(), // reply_to_peer_id
				MTPMessageFwdHeader(), // reply_from
				MTPMessageMedia(), // reply_media
				MTPint(), // reply_to_top_id
				MTPstring(), // quote_text
				MTPVector<MTPMessageEntity>(), // quote_entities
				MTPint(), // quote_offset
				MTPint(), // todo_item_id
				MTPbytes(), // poll_option
				MTPVector<MTPRichText>()) // quote_rich
			: MTPMessageReplyHeader()),
		data.vdate(),
		MTP_string(item->originalText().text),
		media ? *media : MTPMessageMedia(),
		MTPReplyMarkup(),
		entities ? *entities : MTPVector<MTPMessageEntity>(),
		MTPint(), // views
		MTPint(), // forwards
		MTPMessageReplies(),
		MTPint(), // edit_date
		MTPstring(), // post_author
		MTPlong(), // grouped_id
		MTPMessageReactions(),
		MTPVector<MTPRestrictionReason>(),
		period ? *period : MTPint(),
		MTPint(), // quick_reply_shortcut_id
		MTPlong(), // effect
		MTPFactCheck(),
		MTPint(), // report_delivery_until_date
		MTPlong(), // paid_message_stars
		MTPSuggestedPost(),
		MTPint(), // schedule_repeat_period
		MTPstring(), // summary_from_language
		MTPRichMessage()));
}

void Keeper::scheduleFlush() {
	if (_flushScheduled) {
		return;
	}
	_flushScheduled = true;
	crl::on_main(this, [=] {
		flush();
	});
}

void Keeper::flush() {
	_flushScheduled = false;
	if (_pending.empty() && _peersToSave.empty() && _toForget.empty()) {
		return;
	}
	auto peers = std::vector<Peer>();
	peers.reserve(_peersToSave.size());
	for (const auto &peer : base::take(_peersToSave)) {
		peers.push_back(PackPeer(peer));
	}
	async([
		messages = base::take(_pending),
		forget = base::take(_toForget),
		synced = std::vector<int64>(begin(_synced), end(_synced)),
		peers = std::move(peers)
	](Database &database, const Account &account) {
		if (!peers.empty()) {
			database.savePeers(account, peers);
		}
		if (!messages.empty()) {
			auto list = std::vector<Message>();
			list.reserve(messages.size());
			for (const auto &[dialog, message] : messages) {
				list.push_back(PackMessage(dialog, message));
			}
			database.saveMessages(account, list, synced);
		}
		for (const auto &[dialog, ids] : forget) {
			database.forgetMessages(account, dialog, ids);
		}
	});
}

void Keeper::saveReadTill() {
	if (_readTillToSave.empty()) {
		return;
	}
	async([list = base::take(_readTillToSave)](
			Database &database,
			const Account &account) {
		for (const auto &[dialog, till] : list) {
			database.setReadTill(account, dialog, till);
		}
	});
}

void Keeper::dialogReceived(
		not_null<History*> history,
		MsgId topMessageId) {
	const auto peer = history->peer;
	if (peer->isUser() && Tracked(peer)) {
		const auto dialog = DialogId(peer);
		_received[dialog] = aliveTop(dialog, topMessageId.bare);
		_receivedToProcess.emplace(dialog);
	}
	if (!_receivedScheduled) {
		_receivedScheduled = true;
		crl::on_main(this, [=] {
			processReceived();
		});
	}
}

void Keeper::processReceived() {
	if (!_ready) {
		return; // Will be called when everything is loaded.
	}
	_receivedScheduled = false;
	flush();

	for (const auto dialog : base::take(_receivedToProcess)) {
		const auto i = _dialogs.find(dialog);
		if (i == end(_dialogs)) {
			continue; // We don't have anything saved from this chat.
		}
		auto &entry = i->second;
		const auto top = _received[dialog];
		if (!top) {
			if (entry.last > entry.clearedTill) {
				chatIsGone(dialog, 0);
			}
			continue;
		}
		if (entry.syncedTill >= top) {
			_synced.emplace(dialog);
		}
		if (const auto history = _session->data().historyLoaded(
				DialogPeerId(dialog))) {
			const auto till = int64(history->inboxReadTillId().bare);
			if (entry.readTill < till) {
				entry.readTill = till;
				_readTillToSave[dialog] = till;
			}
		}
		if (entry.kept || entry.last > top) {
			chatIsAlive(dialog, top, 0);
		}
		const auto j = _lastDeleted.find(dialog);
		if (j != end(_lastDeleted) && j->second.id > top) {
			applyLast(dialog);
		}
	}
	saveReadTill();
	restoreKept();
}

void Keeper::restoreKept() {
	if (std::exchange(_restored, true)) {
		return;
	}
	_restoreTimer.cancel();

	auto list = std::vector<int64>();
	for (const auto &[dialog, entry] : _dialogs) {
		if (entry.kept
			&& _lastDeleted.contains(dialog)
			&& !_received.contains(dialog)) {
			list.push_back(dialog);
		}
	}
	restore(std::move(list));

	_reconcileTimer.callOnce(kReconcileDelay);
	_preloadTimer.callOnce(kPreloadDelay);
}

void Keeper::restore(std::vector<int64> dialogs) {
	if (dialogs.empty()) {
		return;
	}
	auto last = std::vector<LastDeleted>();
	last.reserve(dialogs.size());
	for (const auto dialog : dialogs) {
		const auto i = _lastDeleted.find(dialog);
		if (i != end(_lastDeleted)) {
			last.push_back(i->second);
		}
	}
	const auto weak = base::make_weak(this);
	async([=, last = std::move(last)](
			Database &database,
			const Account &account) {
		auto ids = base::flat_set<PeerId>();
		for (const auto &entry : last) {
			ids.emplace(DialogPeerId(entry.dialog));
			if (const auto message = UnpackMessage(
					entry.dialog,
					entry.id,
					entry.data)) {
				CollectPeers(*message, ids);
			}
		}
		const auto peers = std::make_shared<std::vector<Peer>>(
			LoadPeers(database, account, ids));
		crl::on_main(weak, [=] {
			perform(int(peers->size()), [=](int index) {
				applyPeer((*peers)[index]);
			}, [=] {
				perform(int(dialogs.size()), [=](int index) {
					restoreOne(dialogs[index]);
				}, nullptr);
			});
		});
	});
}

void Keeper::restoreOne(int64 dialog) {
	const auto i = _dialogs.find(dialog);
	const auto j = _lastDeleted.find(dialog);
	if (i == end(_dialogs) || !i->second.kept || j == end(_lastDeleted)) {
		return; // It could be changed while we were loading everything.
	}
	const auto owner = &_session->data();
	const auto user = owner->user(UserId(BareId(dialog)));
	if (!user->isMinimalLoaded()) {
		// Its real name will be saved as soon as the server sends it.
		_savedPeers.emplace(UnnamedUser(_session, peerToUser(user->id)));
	}
	if (!Tracked(user)) {
		return;
	}
	const auto history = owner->history(user);
	if (!history->folderKnown()) {
		if (const auto folderId = i->second.folder) {
			history->setFolder(owner->folder(folderId));
		} else {
			history->clearFolder();
		}
	}
	const auto unread = j->second.unread;
	history->applyDialogTopMessage(MsgId(0));
	if (!history->unreadCountKnown()) {
		if (const auto till = i->second.readTill) {
			history->setInboxReadTill(MsgId(till));
		}
		history->setUnreadCount(unread);
	}
	history->updateChatListExistence();
}

void Keeper::refresh(std::vector<int64> dialogs) {
	const auto removedCount = _removedCount;
	const auto weak = base::make_weak(this);
	async([=, dialogs = std::move(dialogs)](
			Database &database,
			const Account &account) {
		auto list = std::vector<LastDeleted>();
		for (const auto dialog : dialogs) {
			if (auto last = LoadLast(database, account, dialog)) {
				list.push_back(std::move(*last));
			}
		}
		crl::on_main(weak, [=, list = std::move(list)] {
			if (_removedCount != removedCount) {
				refresh(dialogs);
				return;
			}
			for (const auto dialog : dialogs) {
				_lastDeleted.erase(dialog);
				if (!_ready) {
					_refreshed.emplace(dialog);
				}
			}
			for (const auto &entry : list) {
				_lastDeleted[entry.dialog] = entry;
			}
			for (const auto dialog : dialogs) {
				applyLast(dialog);
			}
		});
	});
}

void Keeper::applyLast(int64 dialog) {
	const auto last = _lastDeleted.find(dialog);
	if (last == end(_lastDeleted)) {
		return;
	}
	const auto history = _session->data().historyLoaded(
		DialogPeerId(dialog));
	const auto i = _dialogs.find(dialog);
	const auto kept = (i != end(_dialogs)) && i->second.kept;
	const auto listed = history
		&& history->folderKnown()
		&& history->lastMessageKnown();
	if (kept && (!listed || !history->lastMessage())) {
		restore({ dialog });
	} else if (listed) {
		if (kept) {
			// It could be in the list already, but not marked as deleted.
			resolveLast(history, last->second);
		}
		const auto item = history->lastServerMessageKnown()
			? history->lastServerMessage()
			: nullptr;
		const auto top = aliveTop(dialog, item ? item->id.bare : 0);
		if (top < last->second.id) {
			history->applyDialogTopMessage(MsgId(top));
			history->updateChatListExistence();
		}
	}
}

int64 Keeper::aliveTop(int64 dialog, int64 top) const {
	const auto i = _cleared.find(dialog);
	return (i != end(_cleared) && i->second == top) ? 0 : top;
}

HistoryItem *Keeper::resolveLast(
		not_null<History*> history,
		const LastDeleted &last) {
	auto found = Found{ .dialog = last.dialog, .id = last.id };
	const auto id = MsgId(last.id);
	if (!history->owner().message(history->peer->id, id)) {
		found.message = UnpackMessage(last.dialog, last.id, last.data);
		if (!found.message && last.stored) {
			found.stored = *last.stored;
		}
	}
	return add(history, found);
}

MsgId Keeper::lastMessageId(
		not_null<History*> history,
		MsgId serverMessageId) {
	if (!history->peer->isUser() || !Tracked(history->peer)) {
		return serverMessageId;
	}
	const auto dialog = DialogId(history->peer);
	const auto i = _lastDeleted.find(dialog);
	if (i == end(_lastDeleted)
		|| i->second.id <= aliveTop(dialog, serverMessageId.bare)) {
		return serverMessageId;
	}
	const auto item = resolveLast(history, i->second);
	if (!item) {
		return serverMessageId;
	} else if (!item->mainView()
		&& !history->isEmpty()
		&& history->loadedAtBottom()) {
		// Only the last message from the server was added there.
		history->setNotLoadedAtBottom();
	}
	return item->id;
}

Unread Keeper::unreadState(
		not_null<History*> history,
		const MTPDdialog &data) {
	auto result = Unread{
		data.vunread_count().v,
		data.vread_inbox_max_id().v,
	};
	const auto dialog = DialogId(history->peer);
	if (aliveTop(dialog, data.vtop_message().v)
		|| !lastMessageId(history, MsgId(0))) {
		return result;
	} else if (history->unreadCountKnown()) {
		return { history->unreadCount(), history->inboxReadTillId() };
	}
	const auto saved = _lastDeleted[dialog].unread;
	if (saved > result.count) {
		result = { saved, MsgId(_dialogs[dialog].readTill) };
	}
	const auto i = _newUnread.find(dialog);
	if (i != end(_newUnread) && int(i->second.size()) > result.count) {
		result = { int(i->second.size()), MsgId(i->second.front() - 1) };
	}
	return result;
}

HistoryItem *Keeper::beforeHistoryClear(
		not_null<History*> history,
		const MTPMessage &message) {
	const auto peer = history->peer;
	if (!IsHistoryClear(message) || !peer->isUser() || !Tracked(peer)) {
		return nullptr;
	}
	received(message);
	flush();

	const auto dialog = DialogId(peer);
	const auto id = int64(IdFromMessage(message).bare);
	auto last = std::optional<LastDeleted>();
	auto found = FoundList();
	Global().queue.sync([&] {
		auto &database = OpenedDatabase();
		database.markDeleted(_account, { id }, State::Deleted);
		database.markDeletedAbsent(_account, dialog, 1, id, {});
		last = LoadLast(database, _account, dialog);
		found = LoadMessages(
			database,
			_account,
			dialog,
			database.deletedIds(_account, dialog, id, id));
	});
	if (last) {
		_lastDeleted[dialog] = std::move(*last);
		scheduleExport();
	}
	if (found.list.empty()) {
		return nullptr;
	}
	applyPeers(found.peers);
	return add(history, found.list.front());
}

bool Keeper::applyHistoryClear(const MTPMessage &message) {
	const auto peerId = PeerFromMessage(message);
	const auto id = IdFromMessage(message);
	if (!IsHistoryClear(message)
		|| !peerIsUser(peerId)
		|| !IsServerMsgId(id)) {
		return false;
	}
	const auto owner = &_session->data();
	const auto user = owner->userLoaded(peerToUser(peerId));
	const auto item = owner->message(peerId, id);
	if (!user
		|| !Tracked(user)
		|| (item && item->Has<HistoryServiceClearHistory>())) {
		return false;
	}
	received(message);
	owner->processNonChannelMessagesDeleted(
		QVector<MTPint>(1, MTP_int(int(id.bare))));
	return true;
}

bool Keeper::hasDeleted(not_null<History*> history) const {
	const auto peer = history->peer;
	if (!Mergeable(peer)) {
		return false;
	} else if (peer->isUser() && !peer->isSelf()) {
		return !_ready || _lastDeleted.contains(DialogId(peer));
	}
	return AyuMessages::hasDeletedMessages(peer, 0);
}

void Keeper::merge(
		not_null<History*> history,
		MsgId aroundId,
		Data::LoadDirection direction,
		bool replied,
		Api::SearchResult &&result,
		Fn<void(Api::SearchResult&&)> done) {
	const auto peer = history->peer;
	if (!Mergeable(peer)) {
		done(std::move(result));
		return;
	}
	flush();

	const auto dialog = DialogId(peer);
	const auto check = replied && Tracked(peer);
	const auto removedCount = _removedCount;
	const auto from = int64(result.noSkipRange.from.bare);
	const auto till = int64(result.noSkipRange.till.bare);
	const auto anchor = int64(aroundId.bare);
	const auto present = SortedIds(result.messageIds);
	auto known = present;
	if (direction != Data::LoadDirection::Around) {
		// Only the messages before or after this one were requested.
		known.insert(ranges::lower_bound(known, anchor), anchor);
	}
	const auto weak = base::make_weak(this);
	async([
		=,
		result = std::move(result),
		done = std::move(done)
	](Database &database, const Account &account) mutable {
		const auto marked = check
			? database.markDeletedAbsent(account, dialog, from, till, known)
			: 0;
		const auto all = database.deletedIds(
			account,
			dialog,
			1,
			int64(ServerMaxMsgId.bare));
		auto window = ChooseWindow(
			all,
			present,
			from,
			till,
			anchor,
			kMergeLimit);
		auto returned = std::vector<int64>();
		for (const auto id : all) {
			if (ranges::binary_search(present, id)) {
				returned.push_back(id);
			}
		}
		const auto total = int(all.size() - returned.size());
		auto found = std::make_shared<FoundList>(
			LoadMessages(database, account, dialog, window.ids));
		crl::on_main(weak, [
			=,
			window = std::move(window),
			result = std::move(result),
			done = std::move(done)
		] {
			if (marked > 0) {
				refresh({ dialog });
				scheduleExport();
			}
			if (check) {
				checkReturned(history, returned);
			}
			applyPeers(found->peers);
			const auto added = std::make_shared<std::vector<MsgId>>();
			perform(int(found->list.size()), [=](int index) {
				if (_removedCount != removedCount) {
					return;
				} else if (const auto item = add(
						history,
						found->list[index])) {
					added->push_back(item->id);
				}
			}, [=] {
				auto copy = result;
				if (_removedCount != removedCount) {
					done(std::move(copy)); // The chat was just cleared.
					return;
				}
				const auto range = MsgRange{
					MsgId(window.from),
					MsgId(window.till),
				};
				auto &ids = copy.messageIds;
				ids.erase(ranges::remove_if(ids, [&](MsgId id) {
					return (id < range.from) || (id > range.till);
				}), end(ids));
				ids.insert(end(ids), begin(*added), end(*added));
				ranges::sort(ids);
				ids.erase(ranges::unique(ids), end(ids));
				const auto failed = int(window.ids.size() - added->size());
				copy.noSkipRange = range;
				copy.fullCount += std::max(total - failed, 0);
				done(std::move(copy));
			});
		});
	});
}

std::vector<MsgId> Keeper::deletedBetween(
		not_null<History*> history,
		const std::vector<MsgId> &present,
		MsgId from,
		MsgId till,
		int limit) {
	const auto peer = history->peer;
	if (!Mergeable(peer)) {
		return {};
	}
	flush();

	const auto dialog = DialogId(peer);
	const auto check = Tracked(peer);
	const auto known = SortedIds(present);
	const auto min = std::max(int64(from.bare), int64(1));
	const auto max = int64((till ? till : ServerMaxMsgId).bare);
	const auto anchor = (from && !till) ? min : max;
	auto marked = 0;
	auto returned = std::vector<int64>();
	auto found = FoundList();
	Global().queue.sync([&] {
		auto &database = OpenedDatabase();
		if (check) {
			marked = database.markDeletedAbsent(
				_account,
				dialog,
				min,
				max,
				known);
		}
		const auto all = database.deletedIds(_account, dialog, min, max);
		for (const auto id : all) {
			if (ranges::binary_search(known, id)) {
				returned.push_back(id);
			}
		}
		const auto window = ChooseWindow(
			all,
			known,
			min,
			max,
			anchor,
			limit);
		found = LoadMessages(database, _account, dialog, window.ids);
	});
	if (marked > 0) {
		refresh({ dialog });
		scheduleExport();
	}
	if (check && !returned.empty()) {
		// The messages from this slice are created right after this.
		crl::on_main(this, [=] {
			checkReturned(history, returned);
		});
	}
	applyPeers(found.peers);
	auto result = std::vector<MsgId>();
	result.reserve(found.list.size());
	for (const auto &entry : found.list) {
		const auto item = add(history, entry);
		if (item && !item->mainView()) {
			result.push_back(item->id);
		}
	}
	return result;
}

void Keeper::checkReturned(
		not_null<History*> history,
		const std::vector<int64> &ids) {
	// The server doesn't return deleted messages, so if there is no other
	// reason then these ones were marked as deleted by a mistake.
	const auto peer = history->peer;
	auto list = std::vector<int64>();
	for (const auto id : ids) {
		const auto item = history->owner().message(peer->id, MsgId(id));
		if (item
			&& !item->isDeleted()
			&& !item->isService()
			&& !_deletedNow.contains(id)) {
			list.push_back(id);
		}
	}
	if (list.empty()) {
		return;
	}
	flush();
	const auto dialog = DialogId(peer);
	async([=](Database &database, const Account &account) {
		database.markAlive(account, dialog, list);
	});
	refresh({ dialog });
}

void Keeper::applyPeer(const Peer &peer) {
	if (const auto applied = UnpackPeer(_session, peer)) {
		_savedPeers.emplace(applied);
	}
}

void Keeper::applyPeers(const std::vector<Peer> &peers) {
	for (const auto &peer : peers) {
		applyPeer(peer);
	}
}

HistoryItem *Keeper::add(not_null<History*> history, const Found &found) {
	const auto owner = &history->owner();
	auto result = owner->message(history->peer->id, MsgId(found.id));
	if (!result) {
		_injecting = true;
		const auto guard = gsl::finally([&] { _injecting = false; });
		if (found.message) {
			result = owner->addNewMessage(
				*found.message,
				MessageFlags(),
				NewMessageType::Existing);
		} else if (found.stored) {
			result = owner->addNewMessage(
				AyuMessages::buildDeletedMessage(history, *found.stored),
				MessageFlags(),
				NewMessageType::Existing);
		}
		if (!result) {
			return nullptr;
		}
	}
	if (!result->isDeleted()) {
		if (result->ttlDestroyAt() > 0) {
			result->applyTTL(0);
		}
		result->setDeleted();
		result->markDeletedAnimated();
	}
	if (!found.file.isEmpty()) {
		attachSavedMedia(result, found.file);
	}
	return result;
}

void Keeper::attachSavedMedia(
		not_null<HistoryItem*> item,
		const QString &path) {
	const auto media = item->media();
	if (const auto photo = media ? media->photo() : nullptr) {
		restorePhoto(item, photo, path);
	} else if (const auto document = media ? media->document() : nullptr) {
		if (document->filepath(true).isEmpty()) {
			document->setLocation(Core::FileLocation(path));
		}
	}
}

void Keeper::restorePhoto(
		not_null<HistoryItem*> item,
		not_null<PhotoData*> photo,
		const QString &path) {
	const auto &location = photo->location(Data::PhotoSize::Large);
	const auto key = location.file().cacheKey();
	if (!key || !_restoredPhotos.emplace(photo->id).second) {
		return;
	}
	const auto id = photo->id;
	const auto origin = Data::FileOrigin(item->fullId());
	const auto weak = base::make_weak(this);
	const auto restore = [=](QByteArray &&bytes) {
		_session->data().cache().put(
			key,
			Storage::Cache::Database::TaggedValue(
				std::move(bytes),
				Data::kImageCacheTag));
		const auto photo = _session->data().photo(id);
		if (photo->loading()) {
			photo->cancel();
		} else if (!photo->failed(Data::PhotoSize::Large)) {
			return;
		}
		photo->clearFailed(Data::PhotoSize::Large);
		photo->load(origin, LoadFromCloudOrLocal, true);
	};
	// The cache has limits, so old photos are removed from it with time.
	_session->data().cache().get(key, [=](QByteArray &&value) {
		if (!value.isEmpty()) {
			return;
		}
		auto file = QFile(path);
		if (file.size() > Storage::kMaxFileInMemory
			|| !file.open(QIODevice::ReadOnly)) {
			return;
		}
		crl::on_main(weak, [=, bytes = file.readAll()]() mutable {
			restore(std::move(bytes));
		});
	});
}

void Keeper::deleted(const QVector<MTPint> &ids) {
	flush();

	const auto owner = &_session->data();
	auto exported = std::vector<int64>();
	auto unknown = std::vector<int64>();
	for (const auto &id : ids) {
		_deletedNow.emplace(id.v);
		const auto item = owner->nonChannelMessage(id.v);
		if (!item) {
			unknown.push_back(id.v);
			continue;
		}
		const auto peer = item->history()->peer;
		if (!item->isDeleted() || !peer->isUser() || !Tracked(peer)) {
			continue;
		}
		const auto dialog = DialogId(peer);
		auto &last = _lastDeleted[dialog];
		if (last.id < id.v) {
			last = LastDeleted{ .dialog = dialog, .id = id.v };
		}
		exported.push_back(id.v);
		checkMediaLater(item);
		verifyLater(dialog);
	}
	const auto weak = base::make_weak(this);
	async([=](Database &database, const Account &account) {
		database.markDeleted(account, exported, State::Exported);
		const auto changed = database.markDeleted(
			account,
			unknown,
			State::Deleted);
		if (changed.empty()) {
			return;
		}
		crl::on_main(weak, [=] {
			refresh(changed);
			for (const auto dialog : changed) {
				verifyLater(dialog);
			}
			scheduleExport();
		});
	});
}

void Keeper::reconcile() {
	// Chats could be deleted while the application wasn't running, they are
	// not in the list that we receive from the server. Check the latest ones
	// right away and all of the others after the whole list is loaded.
	if (_reconciledAll || !Enabled()) {
		return;
	}
	const auto all = std::exchange(_reconciledFirst, true);
	auto list = std::vector<std::pair<int64, int64>>();
	for (const auto &[dialog, entry] : _dialogs) {
		if (!_received.contains(dialog) && entry.last > entry.clearedTill) {
			list.emplace_back(entry.last, dialog);
		}
	}
	ranges::sort(list, std::greater<>());
	if (all) {
		_reconciledAll = true;
	} else {
		if (int(list.size()) > kVerifyLimit) {
			list.resize(kVerifyLimit);
		}
		_reconcileTimer.callOnce(_session->data().chatsListLoaded()
			? kReconcileDelay
			: kReconcileAllDelay);
	}
	auto dialogs = std::vector<int64>();
	dialogs.reserve(list.size());
	for (const auto &[last, dialog] : list) {
		dialogs.push_back(dialog);
	}
	verify(std::move(dialogs));
}

void Keeper::verifyLater(int64 dialog) {
	_toVerify.emplace(dialog);
	if (!_verifyTimer.isActive()) {
		_verifyTimer.callOnce(kVerifyDelay);
	}
}

void Keeper::verify(std::vector<int64> dialogs) {
	for (auto i = 0, count = int(dialogs.size()); i < count;) {
		const auto till = std::min(i + kVerifyLimit, count);
		_verifyBatches.emplace_back(
			begin(dialogs) + i,
			begin(dialogs) + till);
		i = till;
	}
	sendVerify();
}

void Keeper::sendVerify() {
	if (_verifying || _verifyBatches.empty()) {
		return;
	}
	_verifying = true;
	const auto batch = _verifyBatches.front();
	_verifyBatches.pop_front();

	const auto weak = base::make_weak(this);
	async([=](Database &database, const Account &account) {
		auto ids = base::flat_set<PeerId>();
		for (const auto dialog : batch) {
			ids.emplace(DialogPeerId(dialog));
		}
		auto peers = LoadPeers(database, account, ids);
		crl::on_main(weak, [=, peers = std::move(peers)] {
			applyPeers(peers);
			requestVerify(batch);
		});
	});
}

void Keeper::requestVerify(const std::vector<int64> &batch) {
	auto known = std::vector<int64>();
	auto peers = QVector<MTPInputDialogPeer>();
	for (const auto dialog : batch) {
		const auto user = _session->data().userLoaded(
			UserId(BareId(dialog)));
		if (!user) {
			const auto i = _dialogs.find(dialog);
			if (i == end(_dialogs) || !i->second.kept) {
				_unknown.emplace(dialog);
			}
		} else if (Tracked(user)) {
			known.push_back(dialog);
			peers.push_back(MTP_inputDialogPeer(user->input()));
		}
	}
	if (!_unknownTimer.isActive()) {
		checkUnknown();
	}
	if (known.empty()) {
		finishVerify();
		return;
	}
	const auto sureTill = _maxKnownId;
	_api.request(MTPmessages_GetPeerDialogs(
		MTP_vector<MTPInputDialogPeer>(peers)
	)).done([=](const MTPmessages_PeerDialogs &result) {
		applyVerified(known, sureTill, result);
		finishVerify();
	}).fail([=] {
		if (const auto half = int(known.size() / 2)) {
			// One wrong chat shouldn't affect all the others.
			const auto middle = begin(known) + half;
			_verifyBatches.emplace_front(middle, end(known));
			_verifyBatches.emplace_front(begin(known), middle);
		}
		finishVerify();
	}).send();
}

void Keeper::finishVerify() {
	base::call_delayed(kVerifyPause, this, [=] {
		_verifying = false;
		sendVerify();
	});
}

void Keeper::checkUnknown() {
	// There is no access hash for these chats, so the server can't be asked
	// about them. But if all the existing chats are loaded and they aren't
	// among them then they were deleted.
	if (_unknown.empty() || !Enabled()) {
		return;
	}
	const auto owner = &_session->data();
	const auto archive = owner->folderLoaded(Data::Folder::kId);
	if (!owner->chatsListLoaded()) {
		_unknownTimer.callOnce(kUnknownDelay);
		return;
	} else if (archive && !owner->chatsListLoaded(archive)) {
		_session->api().requestDialogs(archive);
		_unknownTimer.callOnce(kUnknownDelay);
		return;
	}
	const auto taken = base::take(_unknown);
	const auto list = std::vector<int64>(begin(taken), end(taken));
	perform(int(list.size()), [=](int index) {
		const auto dialog = list[index];
		if (!_received.contains(dialog)) {
			_received[dialog] = 0;
			chatIsGone(dialog, 0);
		}
	}, nullptr);
}

void Keeper::applyVerified(
		const std::vector<int64> &batch,
		int64 sureTill,
		const MTPmessages_PeerDialogs &result) {
	const auto &data = result.data();
	_session->data().processUsers(data.vusers());
	_session->data().processChats(data.vchats());

	for (const auto &message : data.vmessages().v) {
		received(message);
	}
	flush();

	auto tops = base::flat_map<int64, int64>();
	for (const auto &dialog : data.vdialogs().v) {
		dialog.match([&](const MTPDdialog &data) {
			const auto id = PackPeerId(peerFromMTP(data.vpeer()));
			tops[id] = aliveTop(id, data.vtop_message().v);
		}, [](const auto &) {
		});
	}

	for (const auto dialog : batch) {
		const auto i = tops.find(dialog);
		const auto top = (i != end(tops)) ? i->second : int64(0);
		_received[dialog] = top;
		if (top) {
			chatIsAlive(dialog, top, sureTill);
		} else {
			chatIsGone(dialog, sureTill);
		}
	}
}

void Keeper::chatIsGone(int64 dialog, int64 sureTill) {
	auto &entry = _dialogs[dialog];
	entry.id = dialog;
	const auto i = _lastDeleted.find(dialog);
	if (entry.kept && i != end(_lastDeleted) && i->second.id >= entry.last) {
		applyLast(dialog); // Nothing has changed.
		return;
	}
	const auto history = _session->data().historyLoaded(
		DialogPeerId(dialog));
	if (history && history->folderKnown()) {
		const auto folder = history->folder();
		entry.folder = folder ? folder->id() : 0;
	}
	entry.kept = true;
	async([=, folder = entry.folder](
			Database &database,
			const Account &account) {
		database.setKept(account, dialog, true, folder);
		database.markDeletedAfter(account, dialog, 0, sureTill);
	});
	refresh({ dialog });
	scheduleExport();
}

void Keeper::chatIsAlive(int64 dialog, int64 top, int64 sureTill) {
	auto &entry = _dialogs[dialog];
	entry.id = dialog;
	const auto wasKept = std::exchange(entry.kept, false);
	const auto weak = base::make_weak(this);
	async([=](Database &database, const Account &account) {
		if (wasKept) {
			database.setKept(account, dialog, false, 0);
		}
		if (database.markDeletedAfter(account, dialog, top, sureTill) > 0) {
			crl::on_main(weak, [=] {
				refresh({ dialog });
				scheduleExport();
			});
		}
	});
	if (wasKept && sureTill) {
		// The other side has written once again, show it in the list.
		const auto history = _session->data().historyLoaded(
			DialogPeerId(dialog));
		if (history && history->folderKnown()) {
			_session->data().histories().requestDialogEntry(history);
		}
	}
}

void Keeper::scheduleExport() {
	if (!_exporting && !_exportTimer.isActive()) {
		_exportTimer.callOnce(kExportDelay);
	}
}

void Keeper::exportDeleted() {
	// Deleted messages should be also in the database of AyuGram, this way
	// they're shown in its own list and it saves photos and files for them.
	if (_exporting || !Enabled()) {
		return;
	}
	_exporting = true;
	const auto weak = base::make_weak(this);
	async([=](Database &database, const Account &account) {
		auto found = FoundList();
		auto unreadable = std::vector<int64>();
		auto ids = base::flat_set<PeerId>();
		const auto rows = database.notExported(account, kExportLimit);
		for (const auto &row : rows) {
			auto message = UnpackMessage(row.dialog, row.id, row.data);
			if (!message) {
				unreadable.push_back(row.id);
				continue;
			}
			CollectPeers(*message, ids);
			found.list.push_back({
				.dialog = row.dialog,
				.id = row.id,
				.message = std::move(message),
			});
		}
		database.markDeleted(account, unreadable, State::Exported);
		found.peers = LoadPeers(database, account, ids);
		const auto more = (int(rows.size()) == kExportLimit);
		crl::on_main(weak, [=, found = std::move(found)]() mutable {
			exportList(std::move(found), more);
		});
	});
}

void Keeper::exportList(FoundList &&found, bool more) {
	applyPeers(found.peers);
	const auto list = std::make_shared<std::vector<Found>>(
		std::move(found.list));
	const auto exported = std::make_shared<std::vector<int64>>();
	const auto removedCount = _removedCount;
	perform(int(list->size()), [=](int index) {
		if (_removedCount != removedCount) {
			return; // Will check once again what is left.
		}
		const auto &entry = (*list)[index];
		const auto history = _session->data().history(
			DialogPeerId(entry.dialog));
		exported->push_back(entry.id);
		if (!Tracked(history->peer)) {
			return;
		} else if (const auto item = add(history, entry)) {
			exportOne(item);
		}
	}, [=] {
		_exporting = false;
		async([=](Database &database, const Account &account) {
			database.markDeleted(account, *exported, State::Exported);
		});
		if (more || _removedCount != removedCount) {
			scheduleExport();
		}
	});
}

void Keeper::exportOne(not_null<HistoryItem*> item) {
	const auto media = item->media();
	const auto document = media ? media->document() : nullptr;
	if (!document
		|| document->saveToCache()
		|| document->size <= 0
		|| document->size >= Storage::kMaxFileInMemory) {
		AyuMessages::addDeletedMessage(item);
		return;
	}
	// We could've put this file to the cache ourselves, see loadMedia().
	const auto weak = base::make_weak(this);
	const auto id = item->fullId();
	_session->data().cache().get(document->cacheKey(), [=](
			QByteArray &&value) {
		const auto cached = !value.isEmpty();
		crl::on_main(weak, [=] {
			const auto item = _session->data().message(id);
			const auto media = item ? item->media() : nullptr;
			const auto document = media ? media->document() : nullptr;
			if (document && cached) {
				document->forceToCache(true);
			}
			if (item) {
				AyuMessages::addDeletedMessage(item);
			}
		});
	});
}

void Keeper::messageRemoved(not_null<HistoryItem*> item) {
	const auto peer = item->history()->peer;
	if (!peer->isUser() || !item->isRegular()) {
		return;
	}
	const auto dialog = DialogId(peer);
	const auto id = int64(item->id.bare);
	const auto first = !_toForget.contains(dialog);
	_toForget[dialog].push_back(id);

	const auto i = _lastDeleted.find(dialog);
	const auto last = (i != end(_lastDeleted)) && (i->second.id == id);
	if (last) {
		_lastDeleted.erase(i);
	}
	if (first || last) {
		crl::on_main(this, [=] {
			flush();
			refresh({ dialog });
		});
	}
}

void Keeper::datesRemoved(
		not_null<History*> history,
		TimeId minDate,
		TimeId maxDate) {
	if (!history->peer->isUser()) {
		return;
	}
	flush();
	const auto dialog = DialogId(history->peer);
	++_removedCount;
	async([=](Database &database, const Account &account) {
		database.forgetDates(account, dialog, minDate, maxDate);
	});
	_lastDeleted.erase(dialog);
	refresh({ dialog });
}

void Keeper::historyRemoved(not_null<PeerData*> peer) {
	if (!peer->isUser()) {
		return;
	}
	flush();
	const auto dialog = DialogId(peer);
	++_removedCount;
	_lastDeleted.erase(dialog);
	_received.erase(dialog);
	_toVerify.remove(dialog);
	_unknown.remove(dialog);
	const auto i = _dialogs.find(dialog);
	if (i != end(_dialogs)) {
		i->second.kept = false;
		i->second.last = 0;
	}
	async([=](Database &database, const Account &account) {
		database.forgetDialog(account, dialog);
	});
}

void Keeper::deletedCleared(not_null<PeerData*> peer) {
	flush();
	const auto dialog = DialogId(peer);
	auto ids = std::vector<int64>();
	++_removedCount;
	Global().queue.sync([&] {
		auto &database = OpenedDatabase();
		ids = database.deletedIds(
			_account,
			dialog,
			1,
			int64(ServerMaxMsgId.bare));
		if (peer->isUser()) {
			database.forgetDeleted(_account, dialog);
		}
	});
	_lastDeleted.erase(dialog);
	const auto i = _dialogs.find(dialog);
	if (i != end(_dialogs)) {
		i->second.kept = false;
	}
	crl::on_main(this, [=, peerId = peer->id] {
		// Some of them could be already destroyed by the caller.
		const auto owner = &_session->data();
		auto items = std::vector<not_null<HistoryItem*>>();
		for (const auto id : ids) {
			const auto item = owner->message(peerId, MsgId(id));
			if (item && item->isDeleted()) {
				items.push_back(item);
			}
		}
		if (items.empty()) {
			return;
		}
		owner->notifyItemsAboutToBeDestroyed(items);
		for (const auto &item : items) {
			item->destroy();
		}
		if (const auto history = owner->historyLoaded(peerId)) {
			history->requestChatListMessage();
		}
	});
}

void Keeper::preloadNext() {
	// Messages that were received before the launch are not known until the
	// chat is opened, so they would be lost if the chat gets deleted now.
	if (!Enabled() || int(_preloadTried.size()) >= kPreloadDialogs) {
		return;
	}
	auto best = std::tuple<bool, int64, int64>();
	for (const auto &[dialog, top] : _received) {
		if (top <= 0
			|| _synced.contains(dialog)
			|| _preloadTried.contains(dialog)) {
			continue;
		}
		const auto history = _session->data().historyLoaded(
			DialogPeerId(dialog));
		if (history && Tracked(history->peer)) {
			best = std::max(
				best,
				std::tuple(history->unreadCount() > 0, top, dialog));
		}
	}
	const auto dialog = std::get<2>(best);
	if (!dialog) {
		// The chats list could be still loading.
		_preloadTimer.callOnce(kPreloadCheckAgain);
		return;
	}
	_preloadTried.emplace(dialog);
	preload(dialog, MsgId(0), kPreloadPages);
}

void Keeper::preload(int64 dialog, MsgId offsetId, int pagesLeft) {
	const auto owner = &_session->data();
	const auto user = owner->userLoaded(UserId(BareId(dialog)));
	if (!user) {
		_preloadTimer.callOnce(kPreloadPause);
		return;
	}
	const auto syncedTill = _dialogs[dialog].syncedTill;
	_api.request(MTPmessages_GetHistory(
		user->input(),
		MTP_int(int(offsetId.bare)),
		MTP_int(0), // offset_date
		MTP_int(0), // add_offset
		MTP_int(kPreloadLimit),
		MTP_int(0), // max_id
		MTP_int(int(syncedTill)),
		MTP_long(0) // hash
	)).done([=](const MTPmessages_Messages &result) {
		const auto list = std::make_shared<QVector<MTPMessage>>();
		result.match([](const MTPDmessages_messagesNotModified &) {
		}, [&](const auto &data) {
			owner->processUsers(data.vusers());
			owner->processChats(data.vchats());
			*list = data.vmessages().v;
		});
		const auto history = owner->history(user);
		const auto readTill = history->inboxReadTillId();
		perform(int(list->size()), [=](int index) {
			const auto &message = (*list)[index];
			const auto withMedia = message.match([](const MTPDmessage &data) {
				return data.vmedia().has_value();
			}, [](const auto &) {
				return false;
			});
			if (!withMedia || IdFromMessage(message) <= readTill) {
				received(message);
				return;
			}
			// Photos and files of the unread messages are loaded as well.
			const auto item = owner->addNewMessage(
				message,
				MessageFlags(),
				NewMessageType::Existing);
			if (item) {
				received(message); // It could be created before.
				loadMedia(item);
			}
		}, [=] {
			const auto last = list->isEmpty()
				? MsgId(0)
				: IdFromMessage(list->back());
			if (int(list->size()) >= kPreloadLimit
				&& pagesLeft > 1
				&& last > readTill) {
				base::call_delayed(kPreloadUnreadPause, this, [=] {
					preload(dialog, last, pagesLeft - 1);
				});
			} else {
				preloadFinish(dialog);
			}
		});
	}).fail([=](const MTP::Error &error) {
		_preloadTimer.callOnce(MTP::IsFloodError(error)
			? kPreloadFloodPause
			: kPreloadPause);
	}).send();
}

void Keeper::preloadFinish(int64 dialog) {
	flush();
	auto &entry = _dialogs[dialog];
	entry.syncedTill = std::max(entry.last, _received[dialog]);
	_synced.emplace(dialog);
	async([=, till = entry.syncedTill](
			Database &database,
			const Account &account) {
		database.setSyncedTill(account, dialog, till);
	});
	const auto history = _session->data().historyLoaded(
		DialogPeerId(dialog));
	const auto unread = history && (history->unreadCount() > 0);
	_preloadTimer.callOnce(unread ? kPreloadUnreadPause : kPreloadPause);
}

void Keeper::loadMedia(not_null<HistoryItem*> item) {
	// Usually this is loaded only when the message is shown on the screen.
	const auto peer = item->history()->peer;
	const auto media = item->media();
	if (!media
		|| item->out()
		|| !item->isRegular()
		|| item->isDeleted()
		|| !peer->isUser()
		|| !Tracked(peer)) {
		return;
	}
	using namespace Data::AutoDownload;
	const auto &ayu = AyuSettings::getInstance();
	const auto &settings = _session->settings().autoDownload();
	const auto origin = Data::FileOrigin(item->fullId());
	if (const auto photo = media->photo()) {
		if (ayu.saveDeletedPhotos() && Should(settings, peer, photo)) {
			photo->load(origin, LoadFromCloudOrLocal, true);
		}
		return;
	}
	const auto document = media->document();
	if (!document
		|| document->size <= 0
		|| document->size >= Storage::kMaxFileInMemory
		|| document->loading()
		|| !document->filepath(true).isEmpty()) {
		return;
	}
	const auto allowed = [&](bool save, Type type) {
		return save
			&& settings.shouldDownload(Source::User, type, document->size);
	};
	const auto good = document->isVoiceMessage()
		? allowed(ayu.saveDeletedVoices(), Type::VoiceMessage)
		: document->isVideoMessage()
		? allowed(ayu.saveDeletedRounds(), Type::AutoPlayVideoMessage)
		: document->sticker()
		? ayu.saveDeletedStickers()
		: (document->isAnimation() || document->isGifv())
		? allowed(ayu.saveDeletedGifs(), Type::AutoPlayGIF)
		: document->isVideoFile()
		? allowed(ayu.saveDeletedVideos(), Type::AutoPlayVideo)
		: allowed(
			ayu.saveDeletedFiles(),
			document->isSong() ? Type::Music : Type::File);
	if (!good) {
		return;
	}
	document->forceToCache(true);
	document->save(origin, QString(), LoadFromCloudOrLocal, true);
}

void Keeper::checkMediaLater(not_null<HistoryItem*> item) {
	const auto media = item->media();
	if (!media
		|| (!media->photo() && !media->document())
		|| int(_mediaRetries.size()) >= kMediaRetryLimit) {
		return;
	}
	_mediaRetries.push_back({
		item->fullId(),
		DialogId(item->history()->peer),
		kMediaRetries,
	});
	if (!_mediaTimer.isActive()) {
		_mediaTimer.callOnce(kMediaRetryDelay);
	}
}

void Keeper::retryMedia() {
	// The message could be deleted while its photo was still loading.
	const auto weak = base::make_weak(this);
	async([=, list = base::take(_mediaRetries)](
			Database &database,
			const Account &account) {
		using Entry = std::pair<MediaRetry, AyuMessageBase>;
		const auto left = std::make_shared<std::vector<Entry>>();
		for (const auto &retry : list) {
			auto stored = database.storedMessages(
				account,
				retry.dialog,
				{ int64(retry.id.msg.bare) });
			if (!stored.empty() && stored.front().mediaPath == "/") {
				left->emplace_back(retry, std::move(stored.front()));
			}
		}
		crl::on_main(weak, [=] {
			perform(int(left->size()), [=](int index) {
				auto &[retry, stored] = (*left)[index];
				const auto item = _session->data().message(retry.id);
				if (!item || !item->isDeleted()) {
					return;
				}
				AyuMessages::fetchDeletedMedia(item, stored);
				if (--retry.left > 0) {
					_mediaRetries.push_back(retry);
				}
			}, [=] {
				if (!_mediaRetries.empty() && !_mediaTimer.isActive()) {
					_mediaTimer.callOnce(kMediaRetryDelay * 3);
				}
			});
		});
	});
}

void Keeper::prune() {
	const auto weak = base::make_weak(this);
	async([=, left = _pruneLeft](
			Database &database,
			const Account &account) mutable {
		if (!left) {
			left = database.countAlive(account) - kKeepMessages;
		}
		if (left <= 0) {
			return;
		}
		const auto till = crl::now() + kPartDuration;
		const auto removed = database.removeOldest(
			account,
			int(std::min(left, int64(kPruneLimit))),
			[=] { return crl::now() >= till; });
		left -= removed;
		if (removed > 0 && left > 0) {
			crl::on_main(weak, [=] {
				_pruneLeft = left;
				_pruneTimer.callOnce(kPrunePause);
			});
		}
	});
}

} // namespace

void Start(not_null<Main::Session*> session) {
	AllKeepers().emplace(session, std::make_unique<Keeper>(session));
	session->lifetime().add([=] {
		const auto keeper = AllKeepers().take(session);
	});
}

void MessageReceived(
		not_null<Main::Session*> session,
		const MTPMessage &message) {
	if (const auto keeper = Lookup(session)) {
		keeper->received(message);
	}
}

void MessageSent(
		not_null<HistoryItem*> item,
		const MTPDupdateShortSentMessage &data) {
	if (const auto keeper = Lookup(item->history())) {
		keeper->sent(item, data);
	}
}

void DialogReceived(not_null<History*> history, MsgId topMessageId) {
	if (const auto keeper = Lookup(history)) {
		keeper->dialogReceived(history, topMessageId);
	}
}

void MessagesDeleted(
		not_null<Main::Session*> session,
		const QVector<MTPint> &ids) {
	if (const auto keeper = Lookup(session)) {
		keeper->deleted(ids);
	}
}

MsgId LastMessageId(not_null<History*> history, MsgId serverMessageId) {
	const auto keeper = Lookup(history);
	return keeper
		? keeper->lastMessageId(history, serverMessageId)
		: serverMessageId;
}

Unread UnreadState(not_null<History*> history, const MTPDdialog &data) {
	const auto keeper = Lookup(history);
	return keeper
		? keeper->unreadState(history, data)
		: Unread{ data.vunread_count().v, data.vread_inbox_max_id().v };
}

HistoryItem *BeforeHistoryClear(
		not_null<History*> history,
		const MTPMessage &message) {
	const auto keeper = Lookup(history);
	return keeper ? keeper->beforeHistoryClear(history, message) : nullptr;
}

bool ApplyHistoryClear(
		not_null<Main::Session*> session,
		const MTPMessage &message) {
	const auto keeper = Lookup(session);
	return keeper && keeper->applyHistoryClear(message);
}

bool HasDeleted(not_null<History*> history) {
	const auto keeper = Lookup(history);
	return keeper && keeper->hasDeleted(history);
}

void MergeDeleted(
		not_null<History*> history,
		MsgId aroundId,
		Data::LoadDirection direction,
		Api::SearchResult &&result,
		Fn<void(Api::SearchResult&&)> done) {
	if (const auto keeper = Lookup(history)) {
		keeper->merge(
			history,
			aroundId,
			direction,
			true,
			std::move(result),
			std::move(done));
	} else {
		done(std::move(result));
	}
}

void MergeDeletedOnFail(
		not_null<History*> history,
		MsgId aroundId,
		Data::LoadDirection direction,
		Fn<void(Api::SearchResult&&)> done) {
	const auto around = Data::LoadDirection::Around;
	const auto before = Data::LoadDirection::Before;
	auto result = Api::SearchResult();
	result.noSkipRange = MsgRange{
		(direction == around || direction == before) ? MsgId(0) : aroundId,
		(direction == before) ? aroundId : ServerMaxMsgId,
	};
	if (const auto keeper = Lookup(history)) {
		keeper->merge(
			history,
			aroundId,
			direction,
			false,
			std::move(result),
			std::move(done));
	} else {
		done(std::move(result));
	}
}

std::vector<MsgId> DeletedBetween(
		not_null<History*> history,
		std::vector<MsgId> present,
		MsgId from,
		MsgId till,
		int limit) {
	const auto keeper = Lookup(history);
	return keeper
		? keeper->deletedBetween(history, present, from, till, limit)
		: std::vector<MsgId>();
}

void MessageRemoved(not_null<HistoryItem*> item) {
	if (const auto keeper = Lookup(item->history())) {
		keeper->messageRemoved(item);
	}
}

void DatesRemoved(
		not_null<History*> history,
		TimeId minDate,
		TimeId maxDate) {
	if (const auto keeper = Lookup(history)) {
		keeper->datesRemoved(history, minDate, maxDate);
	}
}

void HistoryRemoved(not_null<PeerData*> peer) {
	if (const auto keeper = Lookup(&peer->session())) {
		keeper->historyRemoved(peer);
	}
}

void DeletedCleared(not_null<PeerData*> peer) {
	if (const auto keeper = Lookup(&peer->session())) {
		keeper->deletedCleared(peer);
	}
}

} // namespace AyuKept
''',

"ayu/data/kept_message.h": r'''
// This is the source code of AyuGram for Desktop.
//
// We do not and cannot prevent the use of our code,
// but be respectful and credit the original author.
//
// Copyright @Radolyn, 2026
#pragma once

#include "ayu/data/kept_storage.h"

class PeerData;

namespace Main {
class Session;
} // namespace Main

namespace AyuKept {

// Messages are saved exactly as they were received from the server. This
// can't be read after an update to a newer version of the protocol, so the
// most important things are also saved in a form that doesn't depend on it.
//
// These methods can be used on any thread.
[[nodiscard]] Message PackMessage(int64 dialog, const MTPMessage &message);
[[nodiscard]] std::optional<MTPMessage> UnpackMessage(
	int64 dialog,
	int64 id,
	const QByteArray &data);

// When the history is cleared the last message is replaced by this one.
[[nodiscard]] bool IsHistoryClear(const MTPMessage &message);

// Everyone who should be known to show this message.
void CollectPeers(const MTPMessage &message, base::flat_set<PeerId> &to);

// Users and channels, only for the main thread.
[[nodiscard]] int64 PackPeerId(PeerId id);
[[nodiscard]] Peer PackPeer(not_null<PeerData*> peer);
[[nodiscard]] Peer PackPeer(const LegacyPeer &peer);
PeerData *UnpackPeer(not_null<Main::Session*> session, const Peer &peer);

// For a chat that was saved without the name of the other side.
[[nodiscard]] not_null<UserData*> UnnamedUser(
	not_null<Main::Session*> session,
	UserId id);

// The list of chats that was saved by the first version of this patch.
[[nodiscard]] std::vector<LegacyPeer> ReadLegacyPeers(int64 userId);

} // namespace AyuKept
''',

"ayu/data/kept_message.cpp": r'''
// This is the source code of AyuGram for Desktop.
//
// We do not and cannot prevent the use of our code,
// but be respectful and credit the original author.
//
// Copyright @Radolyn, 2026
#include "ayu/data/kept_message.h"

#include "core/version.h"
#include "data/data_peer.h"
#include "data/data_peer_id.h"
#include "data/data_session.h"
#include "data/data_user.h"
#include "main/main_session.h"
#include "storage/serialize_peer.h"

#include <QtCore/QDataStream>
#include <QtCore/QFile>
#include <QtCore/QJsonDocument>
#include <QtCore/QJsonObject>

namespace AyuKept {
namespace {

constexpr auto kPortableVersion = qint32(1);

constexpr auto kPeerFull = qint32(1);
constexpr auto kPeerLegacy = qint32(2);

enum class PortableMedia : qint32 {
	None = 0,
	Photo = 1,
	Document = 2,
	Other = 3,
};

constexpr auto kMediaSpoiler = qint32(0x01);
constexpr auto kMediaVoice = qint32(0x02);
constexpr auto kMediaRound = qint32(0x04);
constexpr auto kMediaVideo = qint32(0x08);

template <typename Type>
[[nodiscard]] QByteArray ToBytes(const Type &value) {
	auto buffer = mtpBuffer();
	value.write(buffer);
	return QByteArray(
		reinterpret_cast<const char*>(buffer.constData()),
		buffer.size() * sizeof(mtpPrime));
}

template <typename Type>
[[nodiscard]] std::optional<Type> FromBytes(const QByteArray &bytes) {
	if (bytes.isEmpty() || (bytes.size() % sizeof(mtpPrime))) {
		return std::nullopt;
	}
	auto buffer = mtpBuffer(bytes.size() / sizeof(mtpPrime));
	memcpy(buffer.data(), bytes.constData(), bytes.size());

	auto result = Type();
	auto from = buffer.constData();
	const auto end = from + buffer.size();
	if (!result.read(from, end) || from != end) {
		return std::nullopt;
	}
	return result;
}

[[nodiscard]] bool WithoutMedia(const MTPDmessage &data) {
	// The media disappears after it was viewed once.
	const auto media = data.vmedia();
	return media && media->match([](const MTPDmessageMediaPhoto &data) {
		return !data.vphoto() && data.vttl_seconds();
	}, [](const MTPDmessageMediaDocument &data) {
		return !data.vdocument() && data.vttl_seconds();
	}, [](const auto &) {
		return false;
	});
}

[[nodiscard]] QByteArray PackPortable(const MTPDmessage &data) {
	auto type = PortableMedia::None;
	auto flags = qint32();
	auto bytes = QByteArray();
	if (const auto media = data.vmedia()) {
		media->match([](const MTPDmessageMediaEmpty &) {
		}, [](const MTPDmessageMediaWebPage &) {
		}, [&](const MTPDmessageMediaPhoto &data) {
			if (const auto photo = data.vphoto()) {
				type = PortableMedia::Photo;
				flags = (data.is_spoiler() ? kMediaSpoiler : 0);
				bytes = ToBytes(*photo);
			} else {
				type = PortableMedia::Other;
			}
		}, [&](const MTPDmessageMediaDocument &data) {
			if (const auto document = data.vdocument()) {
				type = PortableMedia::Document;
				flags = (data.is_spoiler() ? kMediaSpoiler : 0)
					| (data.is_voice() ? kMediaVoice : 0)
					| (data.is_round() ? kMediaRound : 0)
					| (data.is_video() ? kMediaVideo : 0);
				bytes = ToBytes(*document);
			} else {
				type = PortableMedia::Other;
			}
		}, [&](const auto &) {
			type = PortableMedia::Other;
		});
	}
	auto replyTo = qint32();
	if (const auto reply = data.vreply_to()) {
		reply->match([&](const MTPDmessageReplyHeader &data) {
			if (!data.vreply_to_peer_id() && !data.is_reply_to_scheduled()) {
				replyTo = data.vreply_to_msg_id().value_or_empty();
			}
		}, [](const MTPDmessageReplyStoryHeader &) {
		});
	}
	const auto from = data.vfrom_id();
	const auto entities = data.ventities();

	auto result = QByteArray();
	auto stream = QDataStream(&result, QIODevice::WriteOnly);
	stream.setVersion(QDataStream::Qt_5_1);
	stream
		<< kPortableVersion
		<< qint32(data.is_out() ? 1 : 0)
		<< quint64(from ? peerFromMTP(*from).value : 0)
		<< qint32(data.vdate().v)
		<< qint32(data.vedit_date().value_or_empty())
		<< quint64(data.vgrouped_id().value_or_empty())
		<< replyTo
		<< data.vmessage().v
		<< (entities ? ToBytes(*entities) : QByteArray())
		<< qint32(type)
		<< flags
		<< bytes;
	return result;
}

[[nodiscard]] std::optional<MTPMessageMedia> UnpackPortableMedia(
		PortableMedia type,
		qint32 flags,
		const QByteArray &bytes) {
	if (type == PortableMedia::Photo) {
		if (const auto photo = FromBytes<MTPPhoto>(bytes)) {
			using Flag = MTPDmessageMediaPhoto::Flag;
			const auto spoiler = (flags & kMediaSpoiler) != 0;
			return MTP_messageMediaPhoto(
				MTP_flags(Flag::f_photo
					| (spoiler ? Flag::f_spoiler : Flag(0))),
				*photo,
				MTPint(), // ttl_seconds
				MTPDocument()); // video
		}
	} else if (type == PortableMedia::Document) {
		if (const auto document = FromBytes<MTPDocument>(bytes)) {
			using Flag = MTPDmessageMediaDocument::Flag;
			return MTP_messageMediaDocument(
				MTP_flags(Flag::f_document
					| ((flags & kMediaSpoiler) ? Flag::f_spoiler : Flag(0))
					| ((flags & kMediaVoice) ? Flag::f_voice : Flag(0))
					| ((flags & kMediaRound) ? Flag::f_round : Flag(0))
					| ((flags & kMediaVideo) ? Flag::f_video : Flag(0))),
				*document,
				MTPVector<MTPDocument>(), // alt_documents
				MTPPhoto(), // video_cover
				MTPint(), // video_timestamp
				MTPint()); // ttl_seconds
		}
	}
	return std::nullopt;
}

[[nodiscard]] std::optional<MTPMessage> UnpackPortable(
		int64 dialog,
		int64 id,
		const QByteArray &data) {
	auto version = qint32();
	auto out = qint32();
	auto from = quint64();
	auto date = qint32();
	auto editDate = qint32();
	auto groupedId = quint64();
	auto replyTo = qint32();
	auto text = QByteArray();
	auto entitiesBytes = QByteArray();
	auto mediaType = qint32();
	auto mediaFlags = qint32();
	auto mediaBytes = QByteArray();

	auto stream = QDataStream(data);
	stream.setVersion(QDataStream::Qt_5_1);
	stream >> version;
	if (version != kPortableVersion) {
		return std::nullopt;
	}
	stream
		>> out
		>> from
		>> date
		>> editDate
		>> groupedId
		>> replyTo
		>> text
		>> entitiesBytes
		>> mediaType
		>> mediaFlags
		>> mediaBytes;
	if (stream.status() != QDataStream::Ok) {
		return std::nullopt;
	}

	const auto media = UnpackPortableMedia(
		PortableMedia(mediaType),
		mediaFlags,
		mediaBytes);
	if (!media && text.isEmpty()) {
		return std::nullopt;
	}
	const auto entities = FromBytes<MTPVector<MTPMessageEntity>>(
		entitiesBytes);

	using Flag = MTPDmessage::Flag;
	const auto flags = (out ? Flag::f_out : Flag(0))
		| (from ? Flag::f_from_id : Flag(0))
		| (editDate ? Flag::f_edit_date : Flag(0))
		| (groupedId ? Flag::f_grouped_id : Flag(0))
		| (replyTo ? Flag::f_reply_to : Flag(0))
		| (entities ? Flag::f_entities : Flag(0))
		| (media ? Flag::f_media : Flag(0));
	return MTPMessage(MTP_message(
		MTP_flags(flags),
		MTP_int(int(id)),
		from ? peerToMTP(PeerId(from)) : MTPPeer(),
		MTPint(), // from_boosts_applied
		MTPstring(), // from_rank
		peerToMTP(PeerId(uint64(dialog))),
		MTPPeer(), // saved_peer_id
		MTPMessageFwdHeader(),
		MTPlong(), // via_bot_id
		MTPlong(), // via_business_bot_id
		MTPPeer(), // guestchat_via_from
		(replyTo
			? MTP_messageReplyHeader(
				MTP_flags(MTPDmessageReplyHeader::Flag::f_reply_to_msg_id),
				MTP_int(replyTo),
				MTPPeer(), // reply_to_peer_id
				MTPMessageFwdHeader(), // reply_from
				MTPMessageMedia(), // reply_media
				MTPint(), // reply_to_top_id
				MTPstring(), // quote_text
				MTPVector<MTPMessageEntity>(), // quote_entities
				MTPint(), // quote_offset
				MTPint(), // todo_item_id
				MTPbytes(), // poll_option
				MTPVector<MTPRichText>()) // quote_rich
			: MTPMessageReplyHeader()),
		MTP_int(date),
		MTP_bytes(text),
		media.value_or(MTPMessageMedia()),
		MTPReplyMarkup(),
		entities.value_or(MTPVector<MTPMessageEntity>()),
		MTPint(), // views
		MTPint(), // forwards
		MTPMessageReplies(),
		MTP_int(editDate),
		MTPstring(), // post_author
		MTP_long(groupedId),
		MTPMessageReactions(),
		MTPVector<MTPRestrictionReason>(),
		MTPint(), // ttl_period
		MTPint(), // quick_reply_shortcut_id
		MTPlong(), // effect
		MTPFactCheck(),
		MTPint(), // report_delivery_until_date
		MTPlong(), // paid_message_stars
		MTPSuggestedPost(),
		MTPint(), // schedule_repeat_period
		MTPstring(), // summary_from_language
		MTPRichMessage()));
}

} // namespace

Message PackMessage(int64 dialog, const MTPMessage &message) {
	auto result = Message{ .dialog = dialog };
	auto portable = QByteArray();
	message.match([](const MTPDmessageEmpty &) {
	}, [&](const MTPDmessageService &data) {
		result.id = data.vid().v;
		result.date = data.vdate().v;
		result.flags = kFlagService | (data.is_out() ? kFlagOutgoing : 0);
	}, [&](const MTPDmessage &data) {
		result.id = data.vid().v;
		result.date = data.vdate().v;
		result.flags = (data.is_out() ? kFlagOutgoing : 0)
			| (WithoutMedia(data) ? kFlagExpired : 0);
		portable = PackPortable(data);
	});
	const auto raw = ToBytes(message);
	const auto size = int32(raw.size());
	result.data.reserve(sizeof(size) + raw.size() + portable.size());
	result.data.append(reinterpret_cast<const char*>(&size), sizeof(size));
	result.data.append(raw);
	result.data.append(portable);
	return result;
}

std::optional<MTPMessage> UnpackMessage(
		int64 dialog,
		int64 id,
		const QByteArray &data) {
	auto size = int32();
	if (data.size() < int(sizeof(size))) {
		return std::nullopt;
	}
	memcpy(&size, data.constData(), sizeof(size));
	if (size < 0 || size > data.size() - int(sizeof(size))) {
		return std::nullopt;
	}
	auto result = FromBytes<MTPMessage>(data.mid(sizeof(size), size));
	const auto good = result && result->match([](const MTPDmessageEmpty &) {
		return false;
	}, [&](const auto &data) {
		return (data.vid().v == id)
			&& (PackPeerId(peerFromMTP(data.vpeer_id())) == dialog);
	});
	return good
		? result
		: UnpackPortable(dialog, id, data.mid(sizeof(size) + size));
}

bool IsHistoryClear(const MTPMessage &message) {
	return (message.type() == mtpc_messageService)
		&& (message.c_messageService().vaction().type()
			== mtpc_messageActionHistoryClear);
}

void CollectPeers(const MTPMessage &message, base::flat_set<PeerId> &to) {
	const auto add = [&](const auto &peer) {
		if (peer) {
			to.emplace(peerFromMTP(*peer));
		}
	};
	message.match([](const MTPDmessageEmpty &) {
	}, [&](const MTPDmessageService &data) {
		to.emplace(peerFromMTP(data.vpeer_id()));
		add(data.vfrom_id());
	}, [&](const MTPDmessage &data) {
		to.emplace(peerFromMTP(data.vpeer_id()));
		add(data.vfrom_id());
		if (const auto bot = data.vvia_bot_id()) {
			to.emplace(peerFromUser(*bot));
		}
		if (const auto forwarded = data.vfwd_from()) {
			forwarded->match([&](const MTPDmessageFwdHeader &data) {
				add(data.vfrom_id());
				add(data.vsaved_from_peer());
				add(data.vsaved_from_id());
			});
		}
		if (const auto reply = data.vreply_to()) {
			reply->match([&](const MTPDmessageReplyHeader &data) {
				add(data.vreply_to_peer_id());
			}, [&](const MTPDmessageReplyStoryHeader &data) {
				to.emplace(peerFromMTP(data.vpeer()));
			});
		}
	});
	to.remove(PeerId(0));
}

int64 PackPeerId(PeerId id) {
	// The same number as the dialog id for private chats.
	return int64(id.value);
}

Peer PackPeer(not_null<PeerData*> peer) {
	auto result = Peer{ .id = PackPeerId(peer->id) };
	auto stream = QDataStream(&result.data, QIODevice::WriteOnly);
	stream.setVersion(QDataStream::Qt_5_1);
	stream << kPeerFull << qint32(AppVersion);
	Serialize::writePeer(stream, peer);
	return result;
}

Peer PackPeer(const LegacyPeer &peer) {
	auto result = Peer{ .id = peer.id };
	auto stream = QDataStream(&result.data, QIODevice::WriteOnly);
	stream.setVersion(QDataStream::Qt_5_1);
	stream
		<< kPeerLegacy
		<< quint64(peer.accessHash)
		<< peer.first
		<< peer.last
		<< peer.username;
	return result;
}

PeerData *UnpackPeer(not_null<Main::Session*> session, const Peer &peer) {
	const auto peerId = PeerId(uint64(peer.id));
	if (const auto loaded = session->data().peerLoaded(peerId)) {
		// What we have received from the server is always newer.
		return loaded;
	}
	auto type = qint32();
	auto stream = QDataStream(peer.data);
	stream.setVersion(QDataStream::Qt_5_1);
	stream >> type;
	if (type == kPeerFull) {
		auto version = qint32();
		stream >> version;
		return (stream.status() == QDataStream::Ok)
			? Serialize::readPeer(session, version, stream)
			: nullptr;
	} else if (type == kPeerLegacy && peerIsUser(peerId)) {
		auto accessHash = quint64();
		auto first = QString();
		auto last = QString();
		auto username = QString();
		stream >> accessHash >> first >> last >> username;
		if (stream.status() != QDataStream::Ok) {
			return nullptr;
		}
		const auto user = UnnamedUser(session, peerToUser(peerId));
		if (!first.isEmpty() || !last.isEmpty()) {
			user->setName(first, last, QString(), username);
		}
		if (accessHash) {
			user->setLoadedStatus(PeerData::LoadedStatus::Normal);
			user->setAccessHash(accessHash);
		}
		return user;
	}
	return nullptr;
}

not_null<UserData*> UnnamedUser(not_null<Main::Session*> session, UserId id) {
	const auto user = session->data().user(id);
	if (!user->isMinimalLoaded()) {
		// It will be replaced as soon as the server sends the real one.
		user->setName(
			u"ID %1"_q.arg(id.bare),
			QString(),
			QString(),
			QString());
		user->setLoadedStatus(PeerData::LoadedStatus::Minimal);
	}
	return user;
}

std::vector<LegacyPeer> ReadLegacyPeers(int64 userId) {
	auto file = QFile(u"./tdata/ayu_kept_chats.json"_q);
	if (!file.open(QIODevice::ReadOnly)) {
		return {};
	}
	const auto list = QJsonDocument::fromJson(
		file.readAll()
	).object().value(QString::number(userId)).toObject();

	auto result = std::vector<LegacyPeer>();
	result.reserve(list.size());
	for (auto i = list.begin(); i != list.end(); ++i) {
		const auto fields = i.value().toObject();
		auto peer = LegacyPeer{
			.id = i.key().toLongLong(),
			.accessHash = fields.value(u"hash"_q).toString().toULongLong(),
			.first = fields.value(u"first"_q).toString(),
			.last = fields.value(u"last"_q).toString(),
			.username = fields.value(u"username"_q).toString(),
		};
		if (peer.id > 0
			&& (peer.accessHash
				|| !peer.first.isEmpty()
				|| !peer.last.isEmpty())) {
			result.push_back(std::move(peer));
		}
	}
	return result;
}

} // namespace AyuKept
''',

"ayu/data/kept_storage.h": r'''
// This is the source code of AyuGram for Desktop.
//
// We do not and cannot prevent the use of our code,
// but be respectful and credit the original author.
//
// Copyright @Radolyn, 2026
#pragma once

#include "ayu/data/entities.h"
#include "storage/storage_encryption.h"

#include <map>
#include <memory>
#include <optional>
#include <string>
#include <vector>

struct sqlite3;
struct sqlite3_stmt;

// Private messages are saved to tdata/ayu_kept.db when they are received,
// so they can be shown after the other side deletes them or the whole chat.
//
// Everything here works on a background queue, never on the main thread.
namespace AyuKept {

struct Account {
	int64 id = 0; // In our database.
	int64 userId = 0; // In the database of AyuGram.
	int64 started = 0; // When it was launched this time.
	::Storage::EncryptionKey key;
};

enum class State {
	Alive = 0,
	Deleted = 1, // Deleted, but still not in the database of AyuGram.
	Exported = 2, // Deleted and saved to the database of AyuGram.
};

constexpr auto kFlagOutgoing = 0x01;
constexpr auto kFlagService = 0x02;
constexpr auto kFlagExpired = 0x04; // Without media, keep the previous data.

struct Message {
	int64 dialog = 0;
	int64 id = 0;
	int32 date = 0;
	int32 flags = 0;
	QByteArray data;
};

struct Peer {
	int64 id = 0;
	QByteArray data;
};

// The previous versions of this patch knew only this about each chat.
struct LegacyPeer {
	int64 id = 0;
	uint64 accessHash = 0;
	QString first;
	QString last;
	QString username;
};

struct Dialog {
	int64 id = 0;
	bool kept = false; // It isn't on the server anymore.
	int32 folder = 0;
	int64 readTill = 0;
	int64 clearedTill = 0;
	int64 syncedTill = 0; // Everything up to this message was saved.
	int64 last = 0; // The last message that we know.
};

struct LastDeleted {
	int64 dialog = 0;
	int64 id = 0;
	QByteArray data; // Empty if it is only in the database of AyuGram.
	std::shared_ptr<const AyuMessageBase> stored; // Used without data.
	int unread = 0; // Only the deleted ones.
};

struct Window {
	int64 from = 0;
	int64 till = 0;
	std::vector<int64> ids;
};

// Takes not more than limit messages to each side of the anchor.
// If some are left out the range becomes shorter, so they load later.
[[nodiscard]] Window ChooseWindow(
	const std::vector<int64> &deleted,
	const std::vector<int64> &present,
	int64 from,
	int64 till,
	int64 anchor,
	int limit);

class Connection final {
public:
	class Query final {
	public:
		Query(Connection *owner, sqlite3_stmt *statement);
		Query(Query &&other);
		~Query();

		Query &operator<<(int64 value);
		Query &operator<<(const QByteArray &value);

		bool next(); // Returns false if there are no more rows.
		int64 integer(int column) const;
		QByteArray bytes(int column) const;
		std::string text(int column) const;
		std::vector<char> blob(int column) const;

	private:
		Connection *_owner = nullptr;
		sqlite3_stmt *_statement = nullptr;
		int _index = 0;

	};

	Connection() = default;
	Connection(const Connection &other) = delete;
	Connection &operator=(const Connection &other) = delete;
	~Connection();

	bool open(const QString &path, bool create);
	void close();
	[[nodiscard]] bool opened() const;
	[[nodiscard]] bool corrupted() const;

	bool execute(const char *sql);
	Query query(const char *sql); // Only for constant strings.
	int changes() const;

	void check(int code, const char *what);

private:
	sqlite3 *_handle = nullptr;
	std::map<const char*, sqlite3_stmt*> _statements;
	bool _corrupted = false;

};

class Database final {
public:
	Database(const QString &path, const QString &ayuPath);
	~Database();

	// Call before all other methods for this account.
	void prepare(const Account &account);
	[[nodiscard]] std::vector<Dialog> dialogs(const Account &account);

	void saveMessages(
		const Account &account,
		const std::vector<Message> &list,
		const std::vector<int64> &syncedDialogs);
	void savePeers(const Account &account, const std::vector<Peer> &list);
	[[nodiscard]] QByteArray peer(const Account &account, int64 id);

	void setKept(
		const Account &account,
		int64 dialog,
		bool kept,
		int32 folder);
	void setReadTill(const Account &account, int64 dialog, int64 till);
	void setSyncedTill(const Account &account, int64 dialog, int64 till);

	// Return dialogs or the count of messages that weren't marked before.
	std::vector<int64> markDeleted(
		const Account &account,
		const std::vector<int64> &ids,
		State state);

	// Messages received after this launch aren't changed by these methods,
	// their deletion is always reported by the server. If you know that all
	// of the messages up to some id are deleted for sure, use sureTill.
	int markDeletedAfter(
		const Account &account,
		int64 dialog,
		int64 id,
		int64 sureTill = 0);
	int markDeletedAbsent(
		const Account &account,
		int64 dialog,
		int64 from,
		int64 till,
		const std::vector<int64> &present);

	// The server has returned them, so they were marked by a mistake.
	void markAlive(
		const Account &account,
		int64 dialog,
		const std::vector<int64> &ids);

	// Private dialogs are positive here, just like in AyuGram.
	[[nodiscard]] std::vector<int64> deletedIds(
		const Account &account,
		int64 dialog,
		int64 from,
		int64 till);
	[[nodiscard]] std::vector<Message> deletedMessages(
		const Account &account,
		int64 dialog,
		int64 from,
		int64 till);

	// From the database of AyuGram, the ids should be sorted.
	[[nodiscard]] std::vector<AyuMessageBase> storedMessages(
		const Account &account,
		int64 dialog,
		const std::vector<int64> &ids);

	[[nodiscard]] std::vector<int64> dialogsWithDeleted(
		const Account &account);
	[[nodiscard]] std::optional<LastDeleted> lastDeleted(
		const Account &account,
		int64 dialog);
	[[nodiscard]] std::vector<Message> notExported(
		const Account &account,
		int limit);

	void forgetMessages(
		const Account &account,
		int64 dialog,
		const std::vector<int64> &ids);
	void forgetDates(
		const Account &account,
		int64 dialog,
		int64 minDate,
		int64 maxDate);
	void forgetDeleted(const Account &account, int64 dialog);
	void forgetDialog(const Account &account, int64 dialog);

	// Deleted messages are always kept, so they aren't counted or removed.
	[[nodiscard]] int64 countAlive(const Account &account);
	int removeOldest(const Account &account, int limit, Fn<bool()> stop);

	// Chats saved by the previous versions of this patch.
	[[nodiscard]] bool legacyImported(const Account &account);
	[[nodiscard]] std::vector<LegacyPeer> legacyPeers(const Account &account);
	void importLegacy(const Account &account, const std::vector<Peer> &peers);

private:
	void open();
	void reopenIfCorrupted();
	[[nodiscard]] int64 run(const Account &account) const;
	[[nodiscard]] int64 clearedTill(const Account &account, int64 dialog);
	[[nodiscard]] int64 lastId(const Account &account, int64 dialog);
	void updateLastId(const Account &account, int64 dialog);
	[[nodiscard]] bool savedAsLast(
		const Account &account,
		const Message &message,
		int64 hash);
	void markUnchangedAsSeen(const Account &account, int64 dialog);
	void addDialog(const Account &account, int64 dialog);
	[[nodiscard]] bool isAlive(
		const Account &account,
		int64 dialog,
		int64 id);

	// There were two of them, each one has used its own place for messages.
	[[nodiscard]] int64 legacyPeersCount(const Account &account);
	[[nodiscard]] bool hasLegacy(const Account &account);
	[[nodiscard]] bool hasCached(const Account &account);
	void exportLegacy(
		const Account &account,
		int64 dialog,
		const std::vector<int64> &ids);
	void exportCached(
		const Account &account,
		int64 dialog,
		const std::vector<int64> &ids);
	int exportAbsent(
		const Account &account,
		int64 dialog,
		int64 from,
		int64 till,
		const std::vector<int64> &present);

	QString _path;
	QString _ayuPath;
	Connection _own;
	Connection _ayu;
	std::map<int64, bool> _legacy;
	std::map<int64, bool> _cached;
	std::map<int64, int64> _runs;

	// Received after this launch, but weren't written once again.
	std::map<int64, std::map<int64, std::vector<int64>>> _unchanged;

};

} // namespace AyuKept
''',

"ayu/data/kept_storage.cpp": r'''
// This is the source code of AyuGram for Desktop.
//
// We do not and cannot prevent the use of our code,
// but be respectful and credit the original author.
//
// Copyright @Radolyn, 2026
#include "ayu/data/kept_storage.h"

#include "ayu/libs/sqlite/sqlite3.h"
#include "base/crc32hash.h"
#include "base/random.h"
#include "base/unixtime.h"
#include "logs.h"

#include <QtCore/QDateTime>
#include <QtCore/QDir>
#include <QtCore/QFile>
#include <QtCore/QFileInfo>

#include <algorithm>
#include <set>

namespace AyuKept {
namespace {

constexpr auto kBusyTimeout = 3000;
constexpr auto kLegacyBatch = 100;
constexpr auto kMaxId = int64(0x7FFFFFFF);
constexpr auto kHeaderSize = int(2 * sizeof(int32));
constexpr auto kSaltSize = int(::Storage::kSaltSize);
constexpr auto kBlockSize = int(::Storage::CtrState::kBlockSize);

// The first version of this patch saved messages that weren't deleted to
// the table of AyuGram, with this bit added to the account id. The second
// one moved them to its own tables: AyuMessageCache and AyuKeptPeer.
constexpr auto kLegacyFlag = int64(1) << 62;

// All indexes have the state, so the messages are not read while searching.
constexpr auto kSchema = R"(
CREATE TABLE IF NOT EXISTS meta(
	account INTEGER NOT NULL,
	name TEXT NOT NULL,
	value BLOB,
	PRIMARY KEY(account, name)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS message(
	account INTEGER NOT NULL,
	dialog INTEGER NOT NULL,
	id INTEGER NOT NULL,
	date INTEGER NOT NULL,
	flags INTEGER NOT NULL,
	state INTEGER NOT NULL,
	seen INTEGER NOT NULL,
	data BLOB NOT NULL,
	PRIMARY KEY(account, dialog, id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS message_by_id
	ON message(account, id, state);
CREATE INDEX IF NOT EXISTS message_deleted
	ON message(account, dialog, id, flags, state) WHERE state > 0;
CREATE INDEX IF NOT EXISTS message_not_exported
	ON message(account, id) WHERE state = 1;
CREATE TABLE IF NOT EXISTS dialog(
	account INTEGER NOT NULL,
	dialog INTEGER NOT NULL,
	last INTEGER NOT NULL DEFAULT 0,
	last_hash INTEGER NOT NULL DEFAULT 0,
	kept INTEGER NOT NULL DEFAULT 0,
	folder INTEGER NOT NULL DEFAULT 0,
	read_till INTEGER NOT NULL DEFAULT 0,
	cleared_till INTEGER NOT NULL DEFAULT 0,
	synced_till INTEGER NOT NULL DEFAULT 0,
	PRIMARY KEY(account, dialog)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS peer(
	account INTEGER NOT NULL,
	peer INTEGER NOT NULL,
	data BLOB NOT NULL,
	PRIMARY KEY(account, peer)
) WITHOUT ROWID;
)";

class Transaction final {
public:
	explicit Transaction(Connection &connection)
	: _connection(connection)
	, _started(connection.execute("BEGIN IMMEDIATE")) {
	}
	Transaction(const Transaction &other) = delete;
	Transaction &operator=(const Transaction &other) = delete;
	~Transaction() {
		if (_started && !_connection.execute("COMMIT")) {
			_connection.execute("ROLLBACK");
		}
	}

private:
	Connection &_connection;
	bool _started = false;

};

// Live chats aren't stored as a plain text, unlike the deleted ones.
[[nodiscard]] QByteArray Encrypt(
		const ::Storage::EncryptionKey &key,
		const QByteArray &data) {
	if (key.empty()) {
		return {};
	}
	const auto full = kHeaderSize + int(data.size());
	const auto padded = ((full + kBlockSize - 1) / kBlockSize) * kBlockSize;
	auto result = QByteArray(kSaltSize + padded, char(0));
	const auto size = int32(data.size());
	const auto checksum = int32(base::crc32(data.constData(), size));
	const auto header = result.data() + kSaltSize;
	memcpy(header, &checksum, sizeof(checksum));
	memcpy(header + sizeof(checksum), &size, sizeof(size));
	if (size > 0) {
		memcpy(header + kHeaderSize, data.constData(), size);
	}
	const auto span = bytes::make_detached_span(result);
	const auto salt = span.subspan(0, kSaltSize);
	base::RandomFill(salt);
	key.prepareCtrState(salt).encrypt(span.subspan(kSaltSize), 0);
	return result;
}

[[nodiscard]] QByteArray Decrypt(
		const ::Storage::EncryptionKey &key,
		const QByteArray &data) {
	const auto padded = int(data.size()) - kSaltSize;
	if (key.empty() || padded < kBlockSize || (padded % kBlockSize)) {
		return {};
	}
	auto copy = data;
	const auto span = bytes::make_detached_span(copy);
	key.prepareCtrState(
		span.subspan(0, kSaltSize)
	).decrypt(span.subspan(kSaltSize), 0);
	auto checksum = int32();
	auto size = int32();
	const auto header = copy.constData() + kSaltSize;
	memcpy(&checksum, header, sizeof(checksum));
	memcpy(&size, header + sizeof(checksum), sizeof(size));
	if (size <= 0
		|| size > padded - kHeaderSize
		|| checksum != int32(base::crc32(header + kHeaderSize, size))) {
		return {};
	}
	return copy.mid(kSaltSize + kHeaderSize, size);
}

[[nodiscard]] bool Contains(const std::vector<int64> &sorted, int64 id) {
	return std::binary_search(begin(sorted), end(sorted), id);
}

[[nodiscard]] int64 LegacyId(const Account &account) {
	return account.userId | kLegacyFlag;
}

[[nodiscard]] QByteArray KeyCheck() {
	return QByteArray("ayu_kept");
}

} // namespace

Window ChooseWindow(
		const std::vector<int64> &deleted,
		const std::vector<int64> &present,
		int64 from,
		int64 till,
		int64 anchor,
		int limit) {
	auto ids = std::vector<int64>();
	ids.reserve(deleted.size());
	for (const auto id : deleted) {
		if (id >= from && id <= till && !Contains(present, id)) {
			ids.push_back(id);
		}
	}
	auto first = begin(ids);
	auto last = end(ids);
	const auto middle = std::lower_bound(first, last, anchor);
	if (middle - first > limit) {
		first = middle - limit;
		from = *first;
	}
	if (last - middle > limit) {
		last = middle + limit;
		till = *(last - 1);
	}
	return { from, till, std::vector<int64>(first, last) };
}

Connection::Query::Query(Connection *owner, sqlite3_stmt *statement)
: _owner(owner)
, _statement(statement) {
}

Connection::Query::Query(Query &&other)
: _owner(other._owner)
, _statement(std::exchange(other._statement, nullptr))
, _index(other._index) {
}

Connection::Query::~Query() {
	if (_statement) {
		sqlite3_reset(_statement);
		sqlite3_clear_bindings(_statement);
	}
}

Connection::Query &Connection::Query::operator<<(int64 value) {
	if (_statement) {
		sqlite3_bind_int64(_statement, ++_index, value);
	}
	return *this;
}

Connection::Query &Connection::Query::operator<<(const QByteArray &value) {
	if (_statement) {
		sqlite3_bind_blob(
			_statement,
			++_index,
			value.constData(),
			int(value.size()),
			SQLITE_TRANSIENT);
	}
	return *this;
}

bool Connection::Query::next() {
	if (!_statement) {
		return false;
	}
	const auto code = sqlite3_step(_statement);
	if (code == SQLITE_ROW) {
		return true;
	} else if (code != SQLITE_DONE) {
		_owner->check(code, sqlite3_sql(_statement));
	}
	return false;
}

int64 Connection::Query::integer(int column) const {
	return _statement ? sqlite3_column_int64(_statement, column) : 0;
}

QByteArray Connection::Query::bytes(int column) const {
	if (!_statement) {
		return {};
	}
	const auto data = sqlite3_column_blob(_statement, column);
	const auto size = sqlite3_column_bytes(_statement, column);
	return (data && size > 0)
		? QByteArray(static_cast<const char*>(data), size)
		: QByteArray();
}

std::string Connection::Query::text(int column) const {
	const auto value = bytes(column);
	return std::string(value.constData(), size_t(value.size()));
}

std::vector<char> Connection::Query::blob(int column) const {
	const auto value = bytes(column);
	return std::vector<char>(value.begin(), value.end());
}

Connection::~Connection() {
	close();
}

bool Connection::open(const QString &path, bool create) {
	close();
	const auto flags = SQLITE_OPEN_READWRITE
		| SQLITE_OPEN_NOMUTEX
		| (create ? SQLITE_OPEN_CREATE : 0);
	const auto code = sqlite3_open_v2(
		path.toUtf8().constData(),
		&_handle,
		flags,
		nullptr);
	if (code != SQLITE_OK) {
		check(code, "open");
		sqlite3_close_v2(std::exchange(_handle, nullptr));
		return false;
	}
	sqlite3_busy_timeout(_handle, kBusyTimeout);
	return true;
}

void Connection::close() {
	for (const auto &[sql, statement] : _statements) {
		sqlite3_finalize(statement);
	}
	_statements.clear();
	if (_handle) {
		sqlite3_close_v2(std::exchange(_handle, nullptr));
	}
	_corrupted = false;
}

bool Connection::opened() const {
	return (_handle != nullptr);
}

bool Connection::corrupted() const {
	return _corrupted;
}

bool Connection::execute(const char *sql) {
	if (!_handle) {
		return false;
	}
	const auto code = sqlite3_exec(_handle, sql, nullptr, nullptr, nullptr);
	if (code != SQLITE_OK) {
		check(code, sql);
	}
	return (code == SQLITE_OK);
}

Connection::Query Connection::query(const char *sql) {
	if (!_handle) {
		return Query(this, nullptr);
	}
	const auto i = _statements.find(sql);
	if (i != end(_statements)) {
		return Query(this, i->second);
	}
	auto statement = (sqlite3_stmt*)nullptr;
	const auto code = sqlite3_prepare_v3(
		_handle,
		sql,
		-1,
		SQLITE_PREPARE_PERSISTENT,
		&statement,
		nullptr);
	if (code != SQLITE_OK) {
		check(code, sql);
		return Query(this, nullptr);
	}
	_statements.emplace(sql, statement);
	return Query(this, statement);
}

int Connection::changes() const {
	return _handle ? sqlite3_changes(_handle) : 0;
}

void Connection::check(int code, const char *what) {
	const auto primary = (code & 0xFF);
	if (primary == SQLITE_CORRUPT || primary == SQLITE_NOTADB) {
		_corrupted = true;
	}
	LOG(("AyuKept Error: %1 (%2) in %3"
		).arg(QString::fromUtf8(sqlite3_errstr(code))
		).arg(code
		).arg(QString::fromUtf8(what).simplified().left(100)));
}

Database::Database(const QString &path, const QString &ayuPath)
: _path(path)
, _ayuPath(ayuPath) {
	open();
}

Database::~Database() = default;

void Database::open() {
	QDir().mkpath(QFileInfo(_path).absolutePath());
	const auto tryOpen = [&] {
		// Large pages, because messages are stored right in the index and
		// hard drives need the same time to read a small or a large page.
		return _own.open(_path, true)
			&& _own.execute("PRAGMA page_size = 16384")
			&& _own.execute("PRAGMA journal_mode = WAL")
			&& _own.execute("PRAGMA wal_autocheckpoint = 256")
			&& _own.execute("PRAGMA synchronous = NORMAL")
			&& _own.execute("PRAGMA temp_store = MEMORY")
			&& _own.execute("PRAGMA cache_size = -4096")
			&& _own.execute(kSchema)
			&& !_own.corrupted();
	};
	if (!tryOpen() && _own.corrupted()) {
		_own.close();
		const auto suffix = u"_broken_%1"_q.arg(
			QDateTime::currentSecsSinceEpoch());
		for (const auto &part : { QString(), u"-wal"_q, u"-shm"_q }) {
			QFile::rename(_path + part, _path + suffix + part);
		}
		if (!tryOpen()) {
			LOG(("AyuKept Error: Could not create the database."));
		}
	}
	if (QFile::exists(_ayuPath)) {
		_ayu.open(_ayuPath, false);
	}
}

void Database::reopenIfCorrupted() {
	if (_own.corrupted()) {
		_own.close();
		_ayu.close();
		open();
	}
}

void Database::prepare(const Account &account) {
	reopenIfCorrupted();

	const auto transaction = Transaction(_own);
	auto known = false;
	auto valid = false;
	{
		auto query = _own.query(
			"SELECT value FROM meta WHERE account = ? AND name = 'key'");
		query << account.id;
		if (query.next()) {
			known = true;
			valid = (Decrypt(account.key, query.bytes(0)) == KeyCheck());
		}
	}
	if (known && !valid) {
		LOG(("AyuKept Error: Saved with a different key, clearing."));
		(_own.query("DELETE FROM message WHERE account = ?")
			<< account.id).next();
		(_own.query("DELETE FROM peer WHERE account = ?")
			<< account.id).next();
		(_own.query("DELETE FROM dialog WHERE account = ?")
			<< account.id).next();
		(_own.query("DELETE FROM meta WHERE account = ?")
			<< account.id).next();
	}
	if (!valid) {
		(_own.query(
			"INSERT INTO meta(account, name, value) VALUES(?, 'key', ?)")
			<< account.id
			<< Encrypt(account.key, KeyCheck())).next();
	}

	// The clock could be changed, but each launch should have a new number.
	auto run = account.started;
	{
		auto query = _own.query(
			"SELECT value FROM meta WHERE account = ? AND name = 'run'");
		query << account.id;
		if (query.next()) {
			run = std::max(run, query.integer(0) + 1);
		}
	}
	(_own.query(
		"INSERT OR REPLACE INTO meta(account, name, value) "
		"VALUES(?, 'run', ?)")
		<< account.id
		<< run).next();
	_runs[account.id] = run;
}

int64 Database::run(const Account &account) const {
	const auto i = _runs.find(account.id);
	return (i != end(_runs)) ? i->second : account.started;
}

std::vector<Dialog> Database::dialogs(const Account &account) {
	auto result = std::vector<Dialog>();
	auto query = _own.query(
		"SELECT dialog, kept, folder, read_till, cleared_till, synced_till, "
		"MAX(last, read_till) FROM dialog WHERE account = ?");
	query << account.id;
	while (query.next()) {
		result.push_back({
			.id = query.integer(0),
			.kept = (query.integer(1) != 0),
			.folder = int32(query.integer(2)),
			.readTill = query.integer(3),
			.clearedTill = query.integer(4),
			.syncedTill = query.integer(5),
			.last = query.integer(6),
		});
	}
	return result;
}

int64 Database::lastId(const Account &account, int64 dialog) {
	auto query = _own.query(
		"SELECT id FROM message WHERE account = ? AND dialog = ? "
		"ORDER BY id DESC LIMIT 1");
	query << account.id << dialog;
	return query.next() ? query.integer(0) : 0;
}

void Database::updateLastId(const Account &account, int64 dialog) {
	(_own.query(
		"UPDATE dialog SET last = ?, last_hash = 0 "
		"WHERE account = ? AND dialog = ?")
		<< lastId(account, dialog)
		<< account.id
		<< dialog).next();
}

void Database::addDialog(const Account &account, int64 dialog) {
	(_own.query("INSERT OR IGNORE INTO dialog(account, dialog) VALUES(?, ?)")
		<< account.id
		<< dialog).next();
}

bool Database::isAlive(const Account &account, int64 dialog, int64 id) {
	auto query = _own.query(
		"SELECT 1 FROM message INDEXED BY message_by_id "
		"WHERE account = ? AND id = ? AND state = 0 AND dialog = ?");
	query << account.id << id << dialog;
	return query.next();
}

bool Database::savedAsLast(
		const Account &account,
		const Message &message,
		int64 hash) {
	{
		auto query = _own.query(
			"SELECT 1 FROM dialog WHERE account = ? AND dialog = ? "
			"AND last = ? AND last_hash = ?");
		query << account.id << message.dialog << message.id << hash;
		if (!query.next()) {
			return false;
		}
	}
	auto query = _own.query(
		"SELECT 1 FROM message INDEXED BY message_deleted "
		"WHERE account = ? AND dialog = ? AND id = ? AND state > 0");
	query << account.id << message.dialog << message.id;
	return !query.next();
}

void Database::markUnchangedAsSeen(const Account &account, int64 dialog) {
	auto &dialogs = _unchanged[account.id];
	const auto i = dialogs.find(dialog);
	if (i == end(dialogs)) {
		return;
	}
	for (const auto id : i->second) {
		(_own.query(
			"UPDATE message SET seen = ? "
			"WHERE account = ? AND dialog = ? AND id = ?")
			<< run(account)
			<< account.id
			<< dialog
			<< id).next();
	}
	dialogs.erase(i);
}

int64 Database::clearedTill(const Account &account, int64 dialog) {
	auto query = _own.query(
		"SELECT cleared_till FROM dialog WHERE account = ? AND dialog = ?");
	query << account.id << dialog;
	return query.next() ? query.integer(0) : 0;
}

void Database::saveMessages(
		const Account &account,
		const std::vector<Message> &list,
		const std::vector<int64> &syncedDialogs) {
	reopenIfCorrupted();

	auto last = std::map<int64, int64>();
	const auto transaction = Transaction(_own);
	for (const auto &message : list) {
		auto &saved = last[message.dialog];
		if (!saved) {
			addDialog(account, message.dialog);
		}
		saved = std::max(saved, message.id);

		// The last messages of all chats are received on each launch.
		const auto hash = 1 + int64(uint32(base::crc32(
			message.data.constData(),
			int(message.data.size()))));
		if (savedAsLast(account, message, hash)) {
			auto &unchanged = _unchanged[account.id][message.dialog];
			if (unchanged.empty() || unchanged.back() != message.id) {
				unchanged.push_back(message.id);
			}
			continue;
		}
		const auto encrypted = Encrypt(account.key, message.data);
		if (encrypted.isEmpty()) {
			continue;
		}
		(_own.query(
			"INSERT INTO message"
			"(account, dialog, id, date, flags, state, seen, data) "
			"VALUES(?, ?, ?, ?, ?, 0, ?, ?) "
			"ON CONFLICT(account, dialog, id) DO UPDATE SET "
			"date = excluded.date, state = 0, seen = excluded.seen, "
			"flags = CASE WHEN excluded.flags & 4 "
			"THEN message.flags ELSE excluded.flags END, "
			"data = CASE WHEN excluded.flags & 4 "
			"THEN message.data ELSE excluded.data END")
			<< account.id
			<< message.dialog
			<< message.id
			<< int64(message.date)
			<< int64(message.flags)
			<< run(account)
			<< encrypted).next();
		(_own.query(
			"UPDATE dialog SET last = ?, last_hash = ? "
			"WHERE account = ? AND dialog = ? AND last <= ?")
			<< message.id
			<< hash
			<< account.id
			<< message.dialog
			<< message.id).next();
	}
	for (const auto &[dialog, id] : last) {
		if (Contains(syncedDialogs, dialog)) {
			(_own.query(
				"UPDATE dialog SET synced_till = ? "
				"WHERE account = ? AND dialog = ? AND synced_till < ?")
				<< id
				<< account.id
				<< dialog
				<< id).next();
		}
	}
}

void Database::savePeers(
		const Account &account,
		const std::vector<Peer> &list) {
	const auto transaction = Transaction(_own);
	for (const auto &peer : list) {
		const auto encrypted = Encrypt(account.key, peer.data);
		if (!encrypted.isEmpty()) {
			(_own.query(
				"INSERT OR REPLACE INTO peer(account, peer, data) "
				"VALUES(?, ?, ?)")
				<< account.id
				<< peer.id
				<< encrypted).next();
		}
	}
}

QByteArray Database::peer(const Account &account, int64 id) {
	auto query = _own.query(
		"SELECT data FROM peer WHERE account = ? AND peer = ?");
	query << account.id << id;
	return query.next()
		? Decrypt(account.key, query.bytes(0))
		: QByteArray();
}

void Database::setKept(
		const Account &account,
		int64 dialog,
		bool kept,
		int32 folder) {
	const auto transaction = Transaction(_own);
	addDialog(account, dialog);
	(_own.query(
		"UPDATE dialog SET kept = ?, folder = ? "
		"WHERE account = ? AND dialog = ?")
		<< int64(kept ? 1 : 0)
		<< int64(folder)
		<< account.id
		<< dialog).next();
}

void Database::setReadTill(
		const Account &account,
		int64 dialog,
		int64 till) {
	(_own.query(
		"UPDATE dialog SET read_till = ? "
		"WHERE account = ? AND dialog = ? AND read_till < ?")
		<< till
		<< account.id
		<< dialog
		<< till).next();
}

void Database::setSyncedTill(
		const Account &account,
		int64 dialog,
		int64 till) {
	(_own.query(
		"UPDATE dialog SET synced_till = ? "
		"WHERE account = ? AND dialog = ? AND synced_till < ?")
		<< till
		<< account.id
		<< dialog
		<< till).next();
}

std::vector<int64> Database::markDeleted(
		const Account &account,
		const std::vector<int64> &ids,
		State state) {
	auto changed = std::set<int64>();
	auto legacy = std::vector<int64>();
	{
		const auto transaction = Transaction(_own);
		for (const auto id : ids) {
			auto dialog = int64();
			auto was = int64();
			{
				auto query = _own.query(
					"SELECT dialog, state FROM message "
					"INDEXED BY message_by_id "
					"WHERE account = ? AND id = ?");
				query << account.id << id;
				if (!query.next()) {
					legacy.push_back(id);
					continue;
				}
				dialog = query.integer(0);
				was = query.integer(1);
			}
			if (was >= int64(state)) {
				continue;
			} else if (state == State::Deleted) {
				legacy.push_back(id); // There could be a saved file.
			}
			(_own.query(
				"UPDATE message SET state = ? "
				"WHERE account = ? AND dialog = ? AND id = ?")
				<< int64(state)
				<< account.id
				<< dialog
				<< id).next();
			if (!was) {
				changed.emplace(dialog);
			}
		}
	}
	if (!legacy.empty() && hasLegacy(account)) {
		// Without this index each search would read the whole table.
		const auto indexed = [&] {
			auto query = _ayu.query(
				"SELECT 1 FROM sqlite_master WHERE type = 'index' "
				"AND name = 'idx_deleted_message_userId_messageId'");
			return query.next();
		}();
		auto dialogs = std::map<int64, std::vector<int64>>();
		for (const auto id : legacy) {
			if (!indexed) {
				break;
			}
			auto query = _ayu.query(
				"SELECT dialogId FROM DeletedMessage "
				"INDEXED BY idx_deleted_message_userId_messageId "
				"WHERE userId = ? AND messageId = ?");
			query << LegacyId(account) << id;
			if (query.next()) {
				dialogs[query.integer(0)].push_back(id);
			}
		}
		for (const auto &[dialog, list] : dialogs) {
			exportLegacy(account, dialog, list);
			changed.emplace(dialog);
		}
	}
	if (!legacy.empty() && hasCached(account)) {
		auto dialogs = std::map<int64, std::vector<int64>>();
		for (const auto id : legacy) {
			auto query = _ayu.query(
				"SELECT dialogId FROM AyuMessageCache "
				"WHERE userId = ? AND messageId = ?");
			query << account.userId << id;
			if (query.next()) {
				dialogs[query.integer(0)].push_back(id);
			}
		}
		for (const auto &[dialog, list] : dialogs) {
			exportCached(account, dialog, list);
			changed.emplace(dialog);
		}
	}
	return { begin(changed), end(changed) };
}

int Database::markDeletedAfter(
		const Account &account,
		int64 dialog,
		int64 id,
		int64 sureTill) {
	markUnchangedAsSeen(account, dialog);
	(_own.query(
		"UPDATE message SET state = 1 WHERE account = ? AND dialog = ? "
		"AND id > ? AND state = 0 AND (seen < ? OR id <= ?)")
		<< account.id
		<< dialog
		<< id
		<< run(account)
		<< sureTill).next();
	const auto changed = _own.changes();
	return changed + exportAbsent(account, dialog, id + 1, kMaxId, {});
}

int Database::markDeletedAbsent(
		const Account &account,
		int64 dialog,
		int64 from,
		int64 till,
		const std::vector<int64> &present) {
	markUnchangedAsSeen(account, dialog);
	auto absent = std::vector<int64>();
	{
		auto query = _own.query(
			"SELECT id FROM message WHERE account = ? AND dialog = ? "
			"AND id >= ? AND id <= ? AND state = 0 AND seen < ?");
		query << account.id << dialog << from << till << run(account);
		while (query.next()) {
			const auto id = query.integer(0);
			if (!Contains(present, id)) {
				absent.push_back(id);
			}
		}
	}
	if (!absent.empty()) {
		const auto transaction = Transaction(_own);
		for (const auto id : absent) {
			(_own.query(
				"UPDATE message SET state = 1 "
				"WHERE account = ? AND dialog = ? AND id = ?")
				<< account.id
				<< dialog
				<< id).next();
		}
	}
	return int(absent.size())
		+ exportAbsent(account, dialog, from, till, present);
}

void Database::markAlive(
		const Account &account,
		int64 dialog,
		const std::vector<int64> &ids) {
	{
		const auto transaction = Transaction(_own);
		for (const auto id : ids) {
			(_own.query(
				"UPDATE message SET state = 0 "
				"WHERE account = ? AND dialog = ? AND id = ? AND state > 0")
				<< account.id
				<< dialog
				<< id).next();
		}
	}
	// Don't remove them, there could be a saved file.
	auto moved = 0;
	const auto transaction = Transaction(_ayu);
	for (const auto id : ids) {
		(_ayu.query(
			"UPDATE DeletedMessage SET userId = ? WHERE userId = ? "
			"AND dialogId = ? AND topicId = 0 AND messageId = ?")
			<< LegacyId(account)
			<< account.userId
			<< dialog
			<< id).next();
		moved += _ayu.changes();
	}
	if (moved > 0) {
		_legacy[account.userId] = true;
	}
}

std::vector<int64> Database::deletedIds(
		const Account &account,
		int64 dialog,
		int64 from,
		int64 till) {
	from = std::max(from, clearedTill(account, dialog) + 1);

	auto result = std::vector<int64>();
	if (dialog > 0) {
		auto query = _own.query(
			"SELECT id FROM message INDEXED BY message_deleted "
			"WHERE account = ? AND dialog = ? AND id >= ? AND id <= ? "
			"AND state > 0");
		query << account.id << dialog << from << till;
		while (query.next()) {
			result.push_back(query.integer(0));
		}
	}
	auto query = _ayu.query(
		"SELECT messageId FROM DeletedMessage "
		"WHERE userId = ? AND dialogId = ? "
		"AND messageId >= ? AND messageId <= ?");
	query << account.userId << dialog << from << till;
	while (query.next()) {
		result.push_back(query.integer(0));
	}
	std::sort(begin(result), end(result));
	result.erase(std::unique(begin(result), end(result)), end(result));
	return result;
}

std::vector<Message> Database::deletedMessages(
		const Account &account,
		int64 dialog,
		int64 from,
		int64 till) {
	auto result = std::vector<Message>();
	auto query = _own.query(
		"SELECT id, date, flags, data FROM message "
		"WHERE account = ? AND dialog = ? AND id >= ? AND id <= ? "
		"AND state > 0");
	query << account.id << dialog << from << till;
	while (query.next()) {
		result.push_back({
			.dialog = dialog,
			.id = query.integer(0),
			.date = int32(query.integer(1)),
			.flags = int32(query.integer(2)),
			.data = Decrypt(account.key, query.bytes(3)),
		});
	}
	return result;
}

std::vector<AyuMessageBase> Database::storedMessages(
		const Account &account,
		int64 dialog,
		const std::vector<int64> &ids) {
	auto result = std::vector<AyuMessageBase>();
	if (ids.empty()) {
		return result;
	}
	// AyuGram reads all of the deleted messages of the chat to find some of
	// them, it takes too long if there are many. Find them in the index and
	// read only what we need.
	auto rows = std::vector<int64>();
	{
		auto query = _ayu.query(
			"SELECT messageId, fakeId FROM DeletedMessage "
			"WHERE userId = ? AND dialogId = ? "
			"AND messageId >= ? AND messageId <= ?");
		query << account.userId << dialog << ids.front() << ids.back();
		while (query.next()) {
			if (Contains(ids, query.integer(0))) {
				rows.push_back(query.integer(1));
			}
		}
	}
	result.reserve(rows.size());
	for (const auto row : rows) {
		auto query = _ayu.query(
			"SELECT fakeId, userId, dialogId, groupedId, peerId, fromId, "
			"topicId, messageId, date, flags, editDate, views, "
			"fwdFlags, fwdFromId, fwdName, fwdDate, fwdPostAuthor, "
			"replyFlags, replyMessageId, replyPeerId, replyTopId, "
			"replyForumTopic, replySerialized, entityCreateDate, "
			"text, textEntities, mediaPath, hqThumbPath, documentType, "
			"documentSerialized, thumbsSerialized, "
			"documentAttributesSerialized, mimeType "
			"FROM DeletedMessage WHERE fakeId = ?");
		query << row;
		if (!query.next()) {
			continue;
		}
		auto column = 0;
		const auto number = [&](auto &field) {
			field = std::decay_t<decltype(field)>(query.integer(column++));
		};
		const auto text = [&](std::string &field) {
			field = query.text(column++);
		};
		const auto blob = [&](std::vector<char> &field) {
			field = query.blob(column++);
		};
		auto &message = result.emplace_back();
		number(message.fakeId);
		number(message.userId);
		number(message.dialogId);
		number(message.groupedId);
		number(message.peerId);
		number(message.fromId);
		number(message.topicId);
		number(message.messageId);
		number(message.date);
		number(message.flags);
		number(message.editDate);
		number(message.views);
		number(message.fwdFlags);
		number(message.fwdFromId);
		text(message.fwdName);
		number(message.fwdDate);
		text(message.fwdPostAuthor);
		number(message.replyFlags);
		number(message.replyMessageId);
		number(message.replyPeerId);
		number(message.replyTopId);
		number(message.replyForumTopic);
		blob(message.replySerialized);
		number(message.entityCreateDate);
		text(message.text);
		blob(message.textEntities);
		text(message.mediaPath);
		text(message.hqThumbPath);
		number(message.documentType);
		blob(message.documentSerialized);
		blob(message.thumbsSerialized);
		blob(message.documentAttributesSerialized);
		text(message.mimeType);
	}
	return result;
}

std::vector<int64> Database::dialogsWithDeleted(const Account &account) {
	auto result = std::set<int64>();
	{
		auto query = _own.query(
			"SELECT DISTINCT dialog FROM message INDEXED BY message_deleted "
			"WHERE account = ? AND state > 0");
		query << account.id;
		while (query.next()) {
			result.emplace(query.integer(0));
		}
	}
	auto query = _ayu.query(
		"SELECT DISTINCT dialogId FROM DeletedMessage "
		"WHERE userId = ? AND dialogId > 0");
	query << account.userId;
	while (query.next()) {
		result.emplace(query.integer(0));
	}
	return { begin(result), end(result) };
}

std::optional<LastDeleted> Database::lastDeleted(
		const Account &account,
		int64 dialog) {
	auto result = LastDeleted{ .dialog = dialog };
	{
		auto query = _own.query(
			"SELECT id FROM message INDEXED BY message_deleted "
			"WHERE account = ? AND dialog = ? AND state > 0 "
			"ORDER BY id DESC LIMIT 1");
		query << account.id << dialog;
		if (query.next()) {
			result.id = query.integer(0);
		}
	}
	{
		auto query = _ayu.query(
			"SELECT messageId FROM DeletedMessage "
			"WHERE userId = ? AND dialogId = ? "
			"ORDER BY messageId DESC LIMIT 1");
		query << account.userId << dialog;
		if (query.next()) {
			result.id = std::max(result.id, query.integer(0));
		}
	}
	auto readTill = int64();
	{
		auto query = _own.query(
			"SELECT read_till, cleared_till FROM dialog "
			"WHERE account = ? AND dialog = ?");
		query << account.id << dialog;
		if (query.next()) {
			readTill = query.integer(0);
			if (query.integer(1) >= result.id) {
				return std::nullopt;
			}
		}
	}
	if (!result.id) {
		return std::nullopt;
	}
	{
		auto query = _own.query(
			"SELECT data FROM message "
			"WHERE account = ? AND dialog = ? AND id = ?");
		query << account.id << dialog << result.id;
		if (query.next()) {
			result.data = Decrypt(account.key, query.bytes(0));
		}
	}
	{
		auto query = _own.query(
			"SELECT COUNT(*) FROM message INDEXED BY message_deleted "
			"WHERE account = ? AND dialog = ? AND id > ? "
			"AND state > 0 AND (flags & 1) = 0");
		query << account.id << dialog << readTill;
		if (query.next()) {
			result.unread = int(query.integer(0));
		}
	}
	return result;
}

std::vector<Message> Database::notExported(
		const Account &account,
		int limit) {
	auto result = std::vector<Message>();
	auto query = _own.query(
		"SELECT dialog, id, date, flags, data FROM message "
		"INDEXED BY message_not_exported "
		"WHERE account = ? AND state = 1 ORDER BY id DESC LIMIT ?");
	query << account.id << int64(limit);
	while (query.next()) {
		result.push_back({
			.dialog = query.integer(0),
			.id = query.integer(1),
			.date = int32(query.integer(2)),
			.flags = int32(query.integer(3)),
			.data = Decrypt(account.key, query.bytes(4)),
		});
	}
	return result;
}

void Database::forgetMessages(
		const Account &account,
		int64 dialog,
		const std::vector<int64> &ids) {
	{
		const auto transaction = Transaction(_own);
		for (const auto id : ids) {
			(_own.query(
				"DELETE FROM message "
				"WHERE account = ? AND dialog = ? AND id = ?")
				<< account.id
				<< dialog
				<< id).next();
		}
		updateLastId(account, dialog);
	}
	if (hasLegacy(account)) {
		const auto transaction = Transaction(_ayu);
		for (const auto id : ids) {
			(_ayu.query(
				"DELETE FROM DeletedMessage WHERE userId = ? "
				"AND dialogId = ? AND topicId = 0 AND messageId = ?")
				<< LegacyId(account)
				<< dialog
				<< id).next();
		}
	}
	if (hasCached(account)) {
		const auto transaction = Transaction(_ayu);
		for (const auto id : ids) {
			(_ayu.query(
				"DELETE FROM AyuMessageCache WHERE userId = ? "
				"AND messageId = ? AND dialogId = ?")
				<< account.userId
				<< id
				<< dialog).next();
		}
	}
}

void Database::forgetDates(
		const Account &account,
		int64 dialog,
		int64 minDate,
		int64 maxDate) {
	(_own.query(
		"DELETE FROM message WHERE account = ? AND dialog = ? "
		"AND date > ? AND date < ?")
		<< account.id
		<< dialog
		<< minDate
		<< maxDate).next();
	updateLastId(account, dialog);
	if (hasLegacy(account)) {
		(_ayu.query(
			"DELETE FROM DeletedMessage WHERE userId = ? "
			"AND dialogId = ? AND date > ? AND date < ?")
			<< LegacyId(account)
			<< dialog
			<< minDate
			<< maxDate).next();
	}
	if (hasCached(account)) {
		(_ayu.query(
			"DELETE FROM AyuMessageCache WHERE userId = ? "
			"AND dialogId = ? AND date > ? AND date < ?")
			<< account.userId
			<< dialog
			<< minDate
			<< maxDate).next();
	}
}

void Database::forgetDeleted(const Account &account, int64 dialog) {
	const auto transaction = Transaction(_own);
	(_own.query(
		"DELETE FROM message "
		"WHERE account = ? AND dialog = ? AND state > 0")
		<< account.id
		<< dialog).next();
	updateLastId(account, dialog);
	(_own.query(
		"UPDATE dialog SET kept = 0 WHERE account = ? AND dialog = ?")
		<< account.id
		<< dialog).next();
}

void Database::forgetDialog(const Account &account, int64 dialog) {
	// All private chats use the same counter for the message ids, so all of
	// the messages that will be received later have a greater id than this.
	auto till = lastId(account, dialog);
	{
		auto query = _own.query("SELECT MAX(id) FROM message WHERE account = ?");
		query << account.id;
		if (query.next()) {
			till = std::max(till, query.integer(0));
		}
	}
	{
		auto query = _ayu.query(
			"SELECT MAX(messageId) FROM DeletedMessage "
			"WHERE userId = ? AND dialogId = ?");
		query << account.userId << dialog;
		if (query.next()) {
			till = std::max(till, query.integer(0));
		}
	}
	{
		const auto transaction = Transaction(_own);
		addDialog(account, dialog);
		(_own.query(
			"DELETE FROM message "
			"WHERE account = ? AND dialog = ? AND id <= ?")
			<< account.id
			<< dialog
			<< till).next();
		(_own.query(
			"UPDATE dialog SET kept = 0, last_hash = 0, "
			"cleared_till = MAX(cleared_till, ?) "
			"WHERE account = ? AND dialog = ?")
			<< till
			<< account.id
			<< dialog).next();
	}
	if (hasLegacy(account)) {
		(_ayu.query(
			"DELETE FROM DeletedMessage WHERE userId = ? "
			"AND dialogId = ? AND topicId = 0 AND messageId <= ?")
			<< LegacyId(account)
			<< dialog
			<< till).next();
	}
	if (hasCached(account)) {
		(_ayu.query(
			"DELETE FROM AyuMessageCache WHERE userId = ? AND dialogId = ?")
			<< account.userId
			<< dialog).next();
	}
}

int64 Database::countAlive(const Account &account) {
	auto result = int64();
	{
		auto query = _own.query(
			"SELECT COUNT(*) FROM message INDEXED BY message_by_id "
			"WHERE account = ?");
		query << account.id;
		if (query.next()) {
			result = query.integer(0);
		}
	}
	auto query = _own.query(
		"SELECT COUNT(*) FROM message INDEXED BY message_deleted "
		"WHERE account = ? AND state > 0");
	query << account.id;
	if (query.next()) {
		result -= query.integer(0);
	}
	return result;
}

int Database::removeOldest(
		const Account &account,
		int limit,
		Fn<bool()> stop) {
	auto result = 0;
	auto entries = std::vector<std::pair<int64, int64>>();
	{
		auto query = _own.query(
			"SELECT dialog, id FROM message INDEXED BY message_by_id "
			"WHERE account = ? AND state = 0 ORDER BY id LIMIT ?");
		query << account.id << int64(limit);
		while (query.next()) {
			entries.emplace_back(query.integer(0), query.integer(1));
		}
	}
	const auto transaction = Transaction(_own);
	for (const auto &[dialog, id] : entries) {
		(_own.query(
			"DELETE FROM message "
			"WHERE account = ? AND dialog = ? AND id = ?")
			<< account.id
			<< dialog
			<< id).next();
		(_own.query(
			"UPDATE dialog SET last_hash = 0 "
			"WHERE account = ? AND dialog = ? AND last = ?")
			<< account.id
			<< dialog
			<< id).next();
		++result;
		if (stop()) {
			break;
		}
	}
	return result;
}

int64 Database::legacyPeersCount(const Account &account) {
	{
		auto query = _ayu.query(
			"SELECT 1 FROM sqlite_master WHERE type = 'table' "
			"AND name = 'AyuKeptPeer'");
		if (!query.next()) {
			return 0;
		}
	}
	auto query = _ayu.query(
		"SELECT COUNT(*) FROM AyuKeptPeer WHERE userId = ?");
	query << account.userId;
	return query.next() ? query.integer(0) : 0;
}

bool Database::legacyImported(const Account &account) {
	auto query = _own.query(
		"SELECT value FROM meta WHERE account = ? AND name = 'legacy'");
	query << account.id;

	// The number changes if the other version was used after this one.
	return query.next()
		&& (query.integer(0) == legacyPeersCount(account));
}

std::vector<LegacyPeer> Database::legacyPeers(const Account &account) {
	auto result = std::vector<LegacyPeer>();
	if (!legacyPeersCount(account)) {
		return result;
	}
	auto query = _ayu.query(
		"SELECT dialogId, accessHash, firstName, lastName, username "
		"FROM AyuKeptPeer WHERE userId = ? "
		"AND (accessHash != 0 OR firstName != '' OR lastName != '')");
	query << account.userId;
	while (query.next()) {
		result.push_back({
			.id = query.integer(0),
			.accessHash = uint64(query.integer(1)),
			.first = QString::fromUtf8(query.bytes(2)),
			.last = QString::fromUtf8(query.bytes(3)),
			.username = QString::fromUtf8(query.bytes(4)),
		});
	}
	return result;
}

void Database::importLegacy(
		const Account &account,
		const std::vector<Peer> &peers) {
	auto last = std::map<int64, int64>();
	const auto add = [&](Connection::Query &query) {
		while (query.next()) {
			auto &entry = last[query.integer(0)];
			entry = std::max(entry, query.integer(1));
		}
	};
	for (const auto userId : { account.userId, LegacyId(account) }) {
		add(_ayu.query(
			"SELECT dialogId, MAX(messageId) FROM DeletedMessage "
			"WHERE userId = ? AND dialogId > 0 GROUP BY dialogId")
			<< userId);
	}
	if (hasCached(account)) {
		add(_ayu.query(
			"SELECT dialogId, MAX(messageId) FROM AyuMessageCache "
			"WHERE userId = ? AND dialogId > 0 GROUP BY dialogId")
			<< account.userId);
	}
	const auto transaction = Transaction(_own);
	for (const auto &peer : peers) {
		(_own.query(
			"INSERT OR IGNORE INTO peer(account, peer, data) "
			"VALUES(?, ?, ?)")
			<< account.id
			<< peer.id
			<< Encrypt(account.key, peer.data)).next();
	}
	for (const auto &[dialog, id] : last) {
		if (dialog == account.userId) {
			continue;
		}
		// It isn't known what was read, so don't show all as unread.
		(_own.query(
			"INSERT OR IGNORE INTO dialog(account, dialog, read_till) "
			"VALUES(?, ?, ?)")
			<< account.id
			<< dialog
			<< id).next();
	}
	(_own.query(
		"INSERT OR REPLACE INTO meta(account, name, value) "
		"VALUES(?, 'legacy', ?)")
		<< account.id
		<< legacyPeersCount(account)).next();
}

bool Database::hasLegacy(const Account &account) {
	const auto i = _legacy.find(account.userId);
	if (i != end(_legacy)) {
		return i->second;
	}
	auto query = _ayu.query(
		"SELECT 1 FROM DeletedMessage WHERE userId = ? LIMIT 1");
	query << LegacyId(account);
	return _legacy.emplace(account.userId, query.next()).first->second;
}

bool Database::hasCached(const Account &account) {
	const auto i = _cached.find(account.userId);
	if (i != end(_cached)) {
		return i->second;
	}
	const auto exists = [&] {
		auto query = _ayu.query(
			"SELECT 1 FROM sqlite_master WHERE type = 'table' "
			"AND name = 'AyuMessageCache'");
		return query.next();
	}();
	auto result = false;
	if (exists) {
		auto query = _ayu.query(
			"SELECT 1 FROM AyuMessageCache WHERE userId = ? LIMIT 1");
		query << account.userId;
		result = query.next();
	}
	_cached.emplace(account.userId, result);
	return result;
}

int Database::exportAbsent(
		const Account &account,
		int64 dialog,
		int64 from,
		int64 till,
		const std::vector<int64> &present) {
	// We don't know when they were received, but if there is the same message
	// in our database and it wasn't marked, then it was received just now.
	const auto absent = [&](Connection::Query &query) {
		auto result = std::vector<int64>();
		while (query.next()) {
			const auto id = query.integer(0);
			if (!Contains(present, id) && !isAlive(account, dialog, id)) {
				result.push_back(id);
			}
		}
		return result;
	};
	auto result = 0;
	if (hasLegacy(account)) {
		const auto ids = absent(_ayu.query(
			"SELECT messageId FROM DeletedMessage "
			"WHERE userId = ? AND dialogId = ? AND topicId = 0 "
			"AND messageId >= ? AND messageId <= ?")
			<< LegacyId(account)
			<< dialog
			<< from
			<< till);
		exportLegacy(account, dialog, ids);
		result += int(ids.size());
	}
	if (hasCached(account)) {
		const auto ids = absent(_ayu.query(
			"SELECT messageId FROM AyuMessageCache "
			"WHERE userId = ? AND dialogId = ? "
			"AND messageId >= ? AND messageId <= ?")
			<< account.userId
			<< dialog
			<< from
			<< till);
		exportCached(account, dialog, ids);
		result += int(ids.size());
	}
	return result;
}

void Database::exportLegacy(
		const Account &account,
		int64 dialog,
		const std::vector<int64> &ids) {
	const auto count = int(ids.size());
	for (auto from = 0; from < count; from += kLegacyBatch) {
		// Short transactions, because AyuGram writes on the main thread.
		const auto till = std::min(from + kLegacyBatch, count);
		const auto transaction = Transaction(_ayu);
		for (auto i = from; i != till; ++i) {
			(_ayu.query(
				"UPDATE DeletedMessage SET userId = ? WHERE userId = ? "
				"AND dialogId = ? AND topicId = 0 AND messageId = ? "
				"AND NOT EXISTS (SELECT 1 FROM DeletedMessage "
				"WHERE userId = ? AND dialogId = ? AND topicId = 0 "
				"AND messageId = ?)")
				<< account.userId
				<< LegacyId(account)
				<< dialog
				<< ids[i]
				<< account.userId
				<< dialog
				<< ids[i]).next();
			(_ayu.query(
				"DELETE FROM DeletedMessage WHERE userId = ? "
				"AND dialogId = ? AND topicId = 0 AND messageId = ?")
				<< LegacyId(account)
				<< dialog
				<< ids[i]).next();
		}
	}
}

void Database::exportCached(
		const Account &account,
		int64 dialog,
		const std::vector<int64> &ids) {
	const auto now = int64(base::unixtime::now());
	const auto count = int(ids.size());
	for (auto from = 0; from < count; from += kLegacyBatch) {
		const auto till = std::min(from + kLegacyBatch, count);
		const auto transaction = Transaction(_ayu);
		for (auto i = from; i != till; ++i) {
			// If the dates are different, it is shown as an edited one.
			(_ayu.query(
				"INSERT INTO DeletedMessage("
				"userId, dialogId, groupedId, peerId, fromId, topicId, "
				"messageId, date, flags, editDate, views, "
				"fwdFlags, fwdFromId, fwdName, fwdDate, fwdPostAuthor, "
				"replyFlags, replyMessageId, replyPeerId, replyTopId, "
				"replyForumTopic, replySerialized, entityCreateDate, "
				"text, textEntities, mediaPath, hqThumbPath, documentType, "
				"documentSerialized, thumbsSerialized, "
				"documentAttributesSerialized, mimeType) "
				"SELECT userId, dialogId, groupedId, dialogId, fromId, 0, "
				"messageId, date, flags, "
				"CASE WHEN editDate = 0 THEN ? ELSE editDate END, views, "
				"0, 0, '', 0, '', 0, 0, 0, 0, 0, X'', ?, "
				"text, textEntities, mediaPath, hqThumbPath, documentType, "
				"documentSerialized, X'', X'', mimeType "
				"FROM AyuMessageCache "
				"WHERE userId = ? AND messageId = ? AND dialogId = ? "
				"AND NOT EXISTS (SELECT 1 FROM DeletedMessage "
				"WHERE userId = ? AND dialogId = ? AND topicId = 0 "
				"AND messageId = ?)")
				<< now
				<< now
				<< account.userId
				<< ids[i]
				<< dialog
				<< account.userId
				<< dialog
				<< ids[i]).next();
			(_ayu.query(
				"DELETE FROM AyuMessageCache "
				"WHERE userId = ? AND messageId = ? AND dialogId = ? "
				"AND EXISTS (SELECT 1 FROM DeletedMessage "
				"WHERE userId = ? AND dialogId = ? AND topicId = 0 "
				"AND messageId = ?)")
				<< account.userId
				<< ids[i]
				<< dialog
				<< account.userId
				<< dialog
				<< ids[i]).next();
		}
	}
}

} // namespace AyuKept
''',

}


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    apply()
