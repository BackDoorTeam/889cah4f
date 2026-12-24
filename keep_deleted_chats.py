"""Патч для AyuGram (форк 889cah4f): удалённые чаты остаются в списке,
удалённые сообщения показываются прямо в чате без лимита. Каждое личное сообщение
сохраняется на диск сразу при получении, во всех аккаунтах. Запускается при сборке."""
from pathlib import Path

SRC = Path(__file__).resolve().parent / "Telegram" / "SourceFiles"


def patch(name, old, new):
    path = SRC / name
    text = path.read_text(encoding="utf-8")
    if new in text:
        return
    if text.count(old) != 1:
        raise SystemExit(f"Patch does not fit: {name}: {ascii(old[:60])}")
    path.write_text(text.replace(old, new), encoding="utf-8")


H = "ayu/data/deleted_injector.h"
CPP = "ayu/data/deleted_injector.cpp"

patch(H, "class History;\n",
      "class History;\nclass HistoryItem;\nclass PeerData;\n\nnamespace Main {\nclass Session;\n} // namespace Main\n")
patch(H, "void markInjectedAsDeleted(not_null<History*> history);\n",
      "void markInjectedAsDeleted(not_null<History*> history);\n"
      "void RememberKeptChat(not_null<PeerData*> peer);\n"
      "void ForgetKeptChat(not_null<PeerData*> peer);\n"
      "void RestoreKeptChats(not_null<Main::Session*> session);\n"
      "void PreloadRecentMessages(not_null<Main::Session*> session);\n"
      "void CacheMessage(not_null<HistoryItem*> item);\n"
      "void PromoteDeleted(\n"
      "\tnot_null<Main::Session*> session,\n"
      "\tconst QVector<MTPint> &data);\n"
      "void ForgetCachedMessages(\n"
      "\tnot_null<History*> history,\n"
      "\tconst QVector<MTPint> &ids);\n"
      "void ForgetCachedChat(not_null<PeerData*> peer);\n"
      "void CacheViewed(\n"
      "\tnot_null<History*> history,\n"
      "\tconst QVector<MTPMessage> &slice);\n")

# пустой чат тоже получает удалённые сообщения
patch(CPP, "|| minId <= 0\n", "|| (minId <= 0 && !slice.isEmpty())\n")
patch(CPP, "} else if (history->owner().message(peer->id, id)) {",
      "} else if (const auto existing = history->owner().message(peer->id, id)\n"
      "\t\t\t; existing && existing->mainView()) {")
patch(CPP, '#include "main/main_session.h"\n',
      '#include "main/main_session.h"\n'
      '#include "apiwrap.h"\n'
      '#include "base/call_delayed.h"\n'
      '#include "data/data_histories.h"\n'
      '#include "data/data_user.h"\n'
      '#include "data/data_media_types.h"\n'
      '#include "data/data_file_origin.h"\n'
      '#include "ayu/data/ayu_database.h"\n'
      '#include "base/unixtime.h"\n\n'
      '#include <QtCore/QSaveFile>\n'
      '#include <QtCore/QFile>\n'
      '#include <QtCore/QJsonDocument>\n'
      '#include <QtCore/QJsonObject>\n')

# без лимита в 200 сообщений на чат
patch(CPP, "constexpr auto kMaxInjectedPerSlice = 200;",
      "constexpr auto kMaxInjectedPerSlice = 1000000;")

# удалённый чат открывается порциями по 50 (новые первыми), остальное при прокрутке
patch(CPP, "\t\tID(minId.bare) - 1,\n",
      "\t\tminId ? (ID(minId.bare) - 1) : ID(0),\n")
patch(CPP, "\t\tkMaxInjectedPerSlice);\n",
      "\t\t(slice.isEmpty() && peer->asUser() && peer->asUser()->accessHash())\n"
      "\t\t\t? 50\n"
      "\t\t\t: kMaxInjectedPerSlice);\n")

BLOCK = r'''
namespace AyuMessages {
namespace {

constexpr auto kPreloadPage = 100; // server maximum per request
constexpr auto kPreloadMessages = 100; // server maximum per request
constexpr auto kPreloadDelay = crl::time(6000);
constexpr auto kPageDelay = crl::time(1500);
constexpr auto kRestoreDelay = crl::time(500);
constexpr auto kReconcileBatch = 100;
constexpr auto kReconcileDelay = crl::time(700);
constexpr auto kRetryDelay = crl::time(30000);
constexpr auto kMaxCachedFile = int64(10 * 1024 * 1024);

[[nodiscard]] ID AccountId(not_null<Main::Session*> session) {
	return session->userId().bare & PeerId::kChatTypeMask;
}

[[nodiscard]] QJsonObject ReadKeptChats() {
	auto file = QFile(u"./tdata/ayu_kept_chats.json"_q);
	if (!file.open(QIODevice::ReadOnly)) {
		return QJsonObject();
	}
	return QJsonDocument::fromJson(file.readAll()).object();
}

void UpdateKeptChat(not_null<PeerData*> peer, bool keep) {
	const auto user = peer->asUser();
	if (!user || user->isSelf()) {
		return;
	}
	const auto self = QString::number(peer->session().userId().bare);
	const auto id = QString::number(peerToUser(peer->id).bare);
	auto root = ReadKeptChats();
	auto account = root.value(self).toObject();
	if (keep) {
		auto data = QJsonObject();
		data.insert(u"hash"_q, QString::number(user->accessHash()));
		data.insert(u"first"_q, user->firstName);
		data.insert(u"last"_q, user->lastName);
		data.insert(u"username"_q, user->username());
		if (account.value(id).toObject() == data) {
			return;
		}
		account.insert(id, data);
	} else {
		account.remove(id);
	}
	root.insert(self, account);
	auto file = QSaveFile(u"./tdata/ayu_kept_chats.json"_q);
	if (file.open(QIODevice::WriteOnly)) {
		file.write(QJsonDocument(root).toJson());
		file.commit();
	}
}

void RestoreKeptChat(not_null<Main::Session*> session, ID dialogId) {
	if (dialogId <= 0 || dialogId == AccountId(session)) {
		return; // groups, channels and Saved Messages
	}
	const auto bare = uint64(dialogId);
	const auto self = QString::number(session->userId().bare);
	const auto data = ReadKeptChats().value(self).toObject()
		.value(QString::number(bare)).toObject();
	const auto user = session->data().user(UserId(bare));
	const auto history = session->data().history(user->id);
	if (history->lastMessage()) {
		return;
	}
	if (!user->isLoaded() && !data.isEmpty()) {
		user->setName(
			data.value(u"first"_q).toString(),
			data.value(u"last"_q).toString(),
			QString(),
			data.value(u"username"_q).toString());
		user->setAccessHash(
			data.value(u"hash"_q).toString().toULongLong());
		user->setLoadedStatus(PeerData::LoadedStatus::Normal);
	} else if (!user->isLoaded()) {
		user->setName(
			u"Deleted chat"_q,
			QString::number(bare),
			QString(),
			QString());
	}
	session->data().histories().requestDialogEntry(history, [=] {
		if (!history->folderKnown()) {
			history->clearFolder();
		}
		if (history->isEmpty() && !history->lastMessage()) {
			history->addOlderSlice(QVector<MTPMessage>());
		}
		history->updateChatListExistence();
	});
}

// Downloads media at once: after deletion there is nothing to download.
void DownloadMedia(not_null<HistoryItem*> item) {
	const auto media = item->media();
	const auto origin = Data::FileOrigin(item->fullId());
	if (const auto photo = media->photo()) {
		photo->load(origin, LoadFromCloudOrLocal, true);
	} else if (const auto document = media->document()) {
		if (document->size < kMaxCachedFile) {
			document->forceToCache(true);
			document->save(origin, QString(), LoadFromCloudOrLocal, true);
		}
	}
}

// Pages back until it meets a message cached during an earlier run.
void PreloadHistory(
		not_null<Main::Session*> session,
		PeerId peerId,
		MsgId offsetId,
		bool known,
		TimeId since) {
	const auto peer = session->data().peer(peerId);
	session->api().request(MTPmessages_GetHistory(
		peer->input(),
		MTP_int(int(offsetId.bare)),
		MTP_int(0), // offset_date
		MTP_int(0), // add_offset
		MTP_int(kPreloadMessages),
		MTP_int(0), // max_id
		MTP_int(0), // min_id
		MTP_long(0) // hash
	)).done([=](const MTPmessages_Messages &result) {
		session->data().processExistingMessages(nullptr, result);
		result.match([](const MTPDmessages_messagesNotModified &) {
		}, [&](const auto &data) {
			const auto userId = AccountId(session);
			auto reached = false;
			auto minId = MsgId(0);
			for (const auto &message : data.vmessages().v) {
				const auto id = IdFromMessage(message);
				if (!minId || id < minId) {
					minId = id;
				}
				const auto rows = AyuDatabase::getCachedMessage(userId, id.bare);
				if (!rows.empty() && rows.front().entityCreateDate < since) {
					reached = true;
				}
			}
			// one message at a time, so the window stays responsive
			CacheViewed(session->data().history(peerId), data.vmessages().v);
			if (known
				&& !reached
				&& data.vmessages().v.size() == kPreloadMessages) {
				base::call_delayed(kPageDelay, session.get(), [=] {
					PreloadHistory(session, peerId, minId, known, since);
				});
			}
		});
	}).send();
}

void PreloadDialogs(
		not_null<Main::Session*> session,
		std::shared_ptr<crl::time> delay,
		TimeId since,
		int folder,
		TimeId offsetDate,
		MsgId offsetId,
		PeerId offsetPeer) {
	using Flags = MTPmessages_GetDialogs::Flags;
	const auto flags = folder
		? Flags(MTPmessages_GetDialogs::Flag::f_folder_id)
		: Flags(0);
	session->api().request(MTPmessages_GetDialogs(
		MTP_flags(flags),
		MTP_int(folder),
		MTP_int(offsetDate),
		MTP_int(int(offsetId.bare)),
		(offsetPeer
			? session->data().peer(offsetPeer)->input()
			: MTP_inputPeerEmpty()),
		MTP_int(kPreloadPage),
		MTP_long(0) // hash
	)).done([=](const MTPmessages_Dialogs &result) {
		result.match([](const MTPDmessages_dialogsNotModified &) {
		}, [&](const auto &data) {
			session->data().processUsers(data.vusers());
			session->data().processChats(data.vchats());
			auto lastDate = TimeId(0);
			auto lastId = MsgId(0);
			auto lastPeer = PeerId(0);
			for (const auto &dialog : data.vdialogs().v) {
				dialog.match([&](const MTPDdialog &fields) {
					const auto peerId = peerFromMTP(fields.vpeer());
					const auto topId = MsgId(fields.vtop_message().v);
					if (peerIsUser(peerId)) {
						*delay += kPreloadDelay;
						base::call_delayed(*delay, session.get(), [=] {
							const auto known = AyuDatabase::hasCachedDialog(
								AccountId(session),
								getDialogIdFromPeer(session->data().peer(peerId)),
								since);
							PreloadHistory(session, peerId, MsgId(0), known, since);
						});
					}
					for (const auto &message : data.vmessages().v) {
						if (IdFromMessage(message) == topId
							&& PeerFromMessage(message) == peerId) {
							if (const auto date = DateFromMessage(message)) {
								lastDate = date;
								lastId = topId;
								lastPeer = peerId;
							}
						}
					}
				}, [](const auto &) {
				});
			}
			const auto more = (result.type() == mtpc_messages_dialogsSlice)
				&& lastDate
				&& (lastPeer != offsetPeer || lastId != offsetId);
			if (more) {
				PreloadDialogs(session, delay, since, folder, lastDate, lastId, lastPeer);
			} else if (!folder) {
				PreloadDialogs(session, delay, since, 1, TimeId(0), MsgId(0), PeerId(0));
			}
		});
	}).fail([=] {
		base::call_delayed(crl::time(30000), session.get(), [=] {
			PreloadDialogs(session, delay, since, folder, offsetDate, offsetId, offsetPeer);
		});
	}).send();
}

// Messages deleted while the app was closed come back as messageEmpty.
void Reconcile(
		not_null<Main::Session*> session,
		std::shared_ptr<std::vector<int>> ids,
		int from) {
	if (from >= int(ids->size())) {
		RestoreKeptChats(session);
		return;
	}
	const auto till = std::min(from + kReconcileBatch, int(ids->size()));
	auto inputs = QVector<MTPInputMessage>();
	inputs.reserve(till - from);
	for (auto i = from; i != till; ++i) {
		inputs.push_back(MTP_inputMessageID(MTP_int((*ids)[i])));
	}
	session->api().request(MTPmessages_GetMessages(
		MTP_vector<MTPInputMessage>(inputs)
	)).done([=](const MTPmessages_Messages &result) {
		auto found = base::flat_set<ID>();
		result.match([](const MTPDmessages_messagesNotModified &) {
		}, [&](const auto &data) {
			const auto userId = AccountId(session);
			for (const auto &message : data.vmessages().v) {
				if (message.type() != mtpc_messageEmpty) {
					continue;
				}
				const auto id = IdFromMessage(message).bare;
				const auto rows = AyuDatabase::getCachedMessage(userId, id);
				if (!rows.empty()
					&& AyuDatabase::promoteCachedMessage(userId, id)) {
					found.emplace(rows.front().dialogId);
				}
			}
		});
		for (const auto dialogId : found) {
			RestoreKeptChat(session, dialogId); // show at once
		}
		base::call_delayed(kReconcileDelay, session.get(), [=] {
			Reconcile(session, ids, till);
		});
	}).fail([=] {
		base::call_delayed(kRetryDelay, session.get(), [=] {
			Reconcile(session, ids, from);
		});
	}).send();
}

} // namespace

void RememberKeptChat(not_null<PeerData*> peer) {
	UpdateKeptChat(peer, true);
}

void ForgetKeptChat(not_null<PeerData*> peer) {
	UpdateKeptChat(peer, false);
}

void RestoreKeptChats(not_null<Main::Session*> session) {
	auto delay = crl::time(0);
	for (const auto dialogId
			: AyuDatabase::getDialogsWithDeletedMessages(AccountId(session))) {
		delay += kRestoreDelay;
		base::call_delayed(delay, session.get(), [=] {
			RestoreKeptChat(session, dialogId);
		});
	}
}

// Saves a private message to disk as soon as it is received.
void CacheMessage(not_null<HistoryItem*> item) {
	const auto peer = item->history()->peer;
	if (!item->isRegular()
		|| item->isService()
		|| !peer->isUser()
		|| peer->isSelf()
		|| !isMessageSavable(item)) {
		return;
	}
	const auto media = item->media();
	if (media && media->ttlSeconds()) {
		return;
	}
	static auto remembered = base::flat_set<PeerData*>();
	if (remembered.emplace(peer.get()).second) {
		UpdateKeptChat(peer, true);
	}
	if (media) {
		DownloadMedia(item);
	}
	cacheIncomingMessage(item);
	if (!media) {
		return;
	}
	const auto session = &item->history()->session();
	const auto fullId = item->fullId();
	for (const auto delay : {
			crl::time(1000),
			crl::time(2000),
			crl::time(5000),
			crl::time(30000),
			crl::time(180000) }) {
		base::call_delayed(delay, session, [=] {
			const auto rows = AyuDatabase::getCachedMessage(
				AccountId(session),
				fullId.msg.bare);
			if (rows.empty()
				|| !rows.front().documentType
				|| rows.front().mediaPath != "/") {
				return; // nothing left to save
			}
			if (const auto later = session->data().message(fullId)) {
				cacheIncomingMessage(later);
			}
		});
	}
}

// Saves messages loaded while a chat is being viewed, a few at a time.
void CacheViewed(
		not_null<History*> history,
		const QVector<MTPMessage> &slice) {
	const auto peer = history->peer;
	if (!peer->isUser() || peer->isSelf()) {
		return;
	}
	const auto session = &history->session();
	const auto peerId = peer->id;
	auto delay = crl::time(500);
	for (const auto &message : slice) {
		const auto id = IdFromMessage(message);
		delay += crl::time(50);
		base::call_delayed(delay, session, [=] {
			const auto item = session->data().message(peerId, id);
			if (!item || item->isDeleted()) {
				return;
			}
			const auto rows = AyuDatabase::getCachedMessage(
				AccountId(session),
				id.bare);
			if (rows.empty()
				|| (rows.front().documentType != 0
					&& rows.front().mediaPath == "/")) {
				CacheMessage(item);
			}
		});
	}
}

void PromoteDeleted(
		not_null<Main::Session*> session,
		const QVector<MTPint> &data) {
	const auto userId = AccountId(session);
	auto promoted = false;
	for (const auto &id : data) {
		if (!session->data().nonChannelMessage(id.v)
			&& AyuDatabase::promoteCachedMessage(userId, id.v)) {
			promoted = true;
		}
	}
	if (promoted) {
		base::call_delayed(crl::time(1000), session.get(), [=] {
			RestoreKeptChats(session);
		});
	}
}

// The user's own deletions must not come back as "deleted".
void ForgetCachedMessages(
		not_null<History*> history,
		const QVector<MTPint> &ids) {
	if (!history->peer->isUser()) {
		return;
	}
	const ID userId = history->session().userId().bare & PeerId::kChatTypeMask;
	for (const auto &id : ids) {
		AyuDatabase::forgetCachedMessage(userId, id.v);
	}
}

void ForgetCachedChat(not_null<PeerData*> peer) {
	const ID userId = peer->session().userId().bare & PeerId::kChatTypeMask;
	AyuDatabase::forgetCachedDialog(userId, getDialogIdFromPeer(peer));
}

void PreloadRecentMessages(not_null<Main::Session*> session) {
	const auto since = TimeId(base::unixtime::now() - 60);
	RestoreKeptChats(session);
	const auto ids = std::make_shared<std::vector<int>>(
		AyuDatabase::getCachedMessageIds(AccountId(session)));
	std::sort(ids->begin(), ids->end(), std::greater<int>()); // newest first
	if (ids->size() > size_t(500)) {
		ids->resize(500); // only the newest saved messages
	}
	base::call_delayed(crl::time(30000), session.get(), [=] {
		Reconcile(session, ids, 0);
	});
	// loading every chat is heavy: only on request
	if (!QFile::exists(u"./tdata/ayu_preload_on.txt"_q)) {
		return;
	}
	base::call_delayed(crl::time(60000), session.get(), [=] {
		PreloadDialogs(
			session,
			std::make_shared<crl::time>(0),
			since,
			0,
			TimeId(0),
			MsgId(0),
			PeerId(0));
	});
}

} // namespace AyuMessages
'''
if "RestoreKeptChats" not in (SRC / CPP).read_text(encoding="utf-8"):
    with open(SRC / CPP, "a", encoding="utf-8") as f:
        f.write(BLOCK)

patch("history/history.cpp",
      "\t\t\tsliceMin,\n\t\t\tupper);\n\t}\n",
      "\t\t\tsliceMin,\n\t\t\tupper);\n"
      "\t} else if (isEmpty() || minMsgId() > MsgId(1)) {\n"
      "\t\tslice = AyuMessages::mergeDeletedIntoSlice(\n"
      "\t\t\tthis,\n\t\t\tslice,\n\t\t\tMsgId(),\n"
      "\t\t\tisEmpty() ? MsgId() : (minMsgId() - 1));\n"
      "\t}\n")

# удалённые новее последнего оставшегося сообщения (непрочитанные чаты)
patch("history/history.cpp",
      "\t\t\texistingMax ? (existingMax + 1) : sliceMin,\n\t\t\tsliceMax);\n\t}\n",
      "\t\t\texistingMax ? (existingMax + 1) : sliceMin,\n\t\t\tsliceMax);\n"
      "\t} else if (!isEmpty()) {\n"
      "\t\tslice = AyuMessages::mergeDeletedIntoSlice(\n"
      "\t\t\tthis,\n\t\t\tslice,\n\t\t\tmaxMsgId() + 1,\n\t\t\tMsgId());\n"
      "\t}\n")

# каждое новое личное сообщение сразу пишется на диск, во всех аккаунтах
patch("history/history.cpp",
      "\t\tapplyMessageChanges(item, message);\n\t}\n\treturn addNewItem(item, newMessage);\n",
      "\t\tapplyMessageChanges(item, message);\n\t}\n"
      "\tif (newMessage) {\n\t\tAyuMessages::CacheMessage(item);\n\t}\n"
      "\treturn addNewItem(item, newMessage);\n")

HELP = "ayu/utils/telegram_helpers.cpp"
patch(HELP, '#include "ayu/ayu_worker.h"\n',
      '#include "ayu/ayu_worker.h"\n#include "ayu/data/deleted_injector.h"\n')
patch(HELP, "\t\tAyuMessages::addDeletedMessage(item);\n",
      "\t\tAyuMessages::addDeletedMessage(item);\n"
      "\t\tAyuMessages::RememberKeptChat(item->history()->peer);\n")

MENU = "ayu/ui/context_menu/context_menu.cpp"
patch(MENU, '#include "ayu/data/messages_storage.h"\n',
      '#include "ayu/data/messages_storage.h"\n#include "ayu/data/deleted_injector.h"\n')
patch(MENU, "AyuMessages::clearDeletedMessages(peer, topicId);\n",
      "AyuMessages::clearDeletedMessages(peer, topicId);\n"
      "\t\t\t\tAyuMessages::ForgetKeptChat(peer);\n")

MAIN = "main/main_session.cpp"
patch(MAIN, '#include "ayu/ayu_settings.h"\n',
      '#include "ayu/ayu_settings.h"\n#include "ayu/data/deleted_injector.h"\n'
      '#include "base/call_delayed.h"\n')
patch(MAIN, "\t// Load current userpic and keep it loaded.\n",
      "\tbase::call_delayed(crl::time(8000), this, [=] {\n"
      "\t\tAyuMessages::PreloadRecentMessages(this);\n"
      "\t});\n\n"
      "\t// Load current userpic and keep it loaded.\n")

# кэш всех личных сообщений в той же базе под отдельным userId
DBH = "ayu/data/ayu_database.h"
patch(DBH, "std::vector<ID> getDialogsWithDeletedMessages(ID userId);\n",
      "std::vector<ID> getDialogsWithDeletedMessages(ID userId);\n"
      "constexpr auto kCacheFlag = ID(1) << 62;\n"
      "std::vector<DeletedMessage> getCachedMessage(ID userId, ID messageId);\n"
      "std::vector<int> getCachedMessageIds(ID userId);\n"
      "bool hasCachedDialog(ID userId, ID dialogId, int before);\n"
      "bool promoteCachedMessage(ID userId, ID messageId);\n"
      "void forgetCachedMessage(ID userId, ID messageId);\n"
      "void forgetCachedDialog(ID userId, ID dialogId);\n")

# без индекса поиск в большой базе подвешивал бы программу
patch("ayu/data/ayu_database.cpp", "\tmake_table<DeletedMessage>(\n",
      "\tmake_index(\"idx_deleted_message_userId_messageId\",\n"
      "\t\t\t   column<DeletedMessage>(&DeletedMessage::userId),\n"
      "\t\t\t   column<DeletedMessage>(&DeletedMessage::messageId)),\n"
      "\tmake_table<DeletedMessage>(\n")

DB_BLOCK = r"""
namespace AyuDatabase {

std::vector<DeletedMessage> getCachedMessage(ID userId, ID messageId) {
	const auto cached = userId | kCacheFlag;
	const auto lock = std::scoped_lock(Mutex());
	try {
		return storage.get_all<DeletedMessage>(
			where(
				column<DeletedMessage>(&DeletedMessage::userId) == cached and
				column<DeletedMessage>(&DeletedMessage::messageId) == messageId));
	} catch (std::exception &ex) {
		LOG(("Failed to get cached message: %1").arg(ex.what()));
		return {};
	}
}

std::vector<int> getCachedMessageIds(ID userId) {
	const auto cached = userId | kCacheFlag;
	const auto lock = std::scoped_lock(Mutex());
	try {
		return storage.select(
			column<DeletedMessage>(&DeletedMessage::messageId),
			where(column<DeletedMessage>(&DeletedMessage::userId) == cached));
	} catch (std::exception &ex) {
		LOG(("Failed to list cached messages: %1").arg(ex.what()));
		return {};
	}
}

bool hasCachedDialog(ID userId, ID dialogId, int before) {
	const auto cached = userId | kCacheFlag;
	const auto lock = std::scoped_lock(Mutex());
	try {
		return storage.count<DeletedMessage>(
			where(
				column<DeletedMessage>(&DeletedMessage::userId) == cached and
				column<DeletedMessage>(&DeletedMessage::dialogId) == dialogId and
				column<DeletedMessage>(&DeletedMessage::entityCreateDate) < before)) > 0;
	} catch (std::exception &) {
		return false;
	}
}

void forgetCachedMessage(ID userId, ID messageId) {
	const auto cached = userId | kCacheFlag;
	const auto lock = std::scoped_lock(Mutex());
	try {
		storage.remove_all<DeletedMessage>(
			where(
				column<DeletedMessage>(&DeletedMessage::userId) == cached and
				column<DeletedMessage>(&DeletedMessage::messageId) == messageId));
	} catch (std::exception &) {
	}
}

void forgetCachedDialog(ID userId, ID dialogId) {
	const auto cached = userId | kCacheFlag;
	const auto lock = std::scoped_lock(Mutex());
	try {
		storage.remove_all<DeletedMessage>(
			where(
				column<DeletedMessage>(&DeletedMessage::userId) == cached and
				column<DeletedMessage>(&DeletedMessage::dialogId) == dialogId));
	} catch (std::exception &) {
	}
}

bool promoteCachedMessage(ID userId, ID messageId) {
	const auto rows = getCachedMessage(userId, messageId);
	if (rows.empty()) {
		return false;
	}
	auto message = rows.front();
	message.userId = userId;
	addDeletedMessage(message);
	forgetCachedMessage(userId, messageId);
	return true;
}

} // namespace AyuDatabase
"""


def append(name, marker, block):
    if marker not in (SRC / name).read_text(encoding="utf-8"):
        with open(SRC / name, "a", encoding="utf-8") as f:
            f.write(block)


append("ayu/data/ayu_database.cpp", "promoteCachedMessage", DB_BLOCK)

patch("ayu/data/messages_storage.h",
      "void addDeletedMessage(not_null<HistoryItem*> item);\n",
      "void addDeletedMessage(not_null<HistoryItem*> item);\n"
      "void cacheIncomingMessage(not_null<HistoryItem*> item);\n")
append("ayu/data/messages_storage.cpp", "cacheIncomingMessage", r"""
namespace AyuMessages {

void cacheIncomingMessage(not_null<HistoryItem*> item) {
	DeletedMessage message;
	map(item, message);
	if (message.text.empty() && message.documentType == 0) {
		return;
	}
	message.userId |= AyuDatabase::kCacheFlag;
	AyuDatabase::addDeletedMessage(message);
	if (message.mediaPath.size() > 1) {
		AyuDatabase::updateDeletedMessageMedia(
			message.userId,
			message.dialogId,
			message.messageId,
			message.mediaPath,
			message.hqThumbPath);
	}
	fetchDeletedMedia(item, message);
}

} // namespace AyuMessages
""")

# удаление, о котором пришло уведомление, а сообщение не загружено в память
SESSION = "data/data_session.cpp"
patch(SESSION, '#include "ayu/data/messages_storage.h"\n',
      '#include "ayu/data/messages_storage.h"\n#include "ayu/data/deleted_injector.h"\n')
patch(SESSION, "\tTgw::ClearNonChannelStorage(_session, data);\n",
      "\tTgw::ClearNonChannelStorage(_session, data);\n"
      "\tAyuMessages::PromoteDeleted(_session, data);\n")

# свои удаления с этого компьютера не считаются чужими
HIST = "data/data_histories.cpp"
patch(HIST, '#include "ayu/data/messages_storage.h"\n',
      '#include "ayu/data/messages_storage.h"\n#include "ayu/data/deleted_injector.h"\n')
patch(HIST, "\t\tconst QVector<MTPint> &ids,\n\t\tbool revoke) {\n",
      "\t\tconst QVector<MTPint> &ids,\n\t\tbool revoke) {\n"
      "\tAyuMessages::ForgetCachedMessages(history, ids);\n")
patch(HIST, "\t\tbool justClear,\n\t\tbool revoke) {\n",
      "\t\tbool justClear,\n\t\tbool revoke) {\n"
      "\tAyuMessages::ForgetCachedChat(history->peer);\n")

# открытая (пролистанная) переписка тоже сохраняется
for _name in ("addOlderSlice", "addNewerSlice"):
    _head = f"void History::{_name}(const QVector<MTPMessage> &sliceFromServer) {{\n"
    patch("history/history.cpp", _head,
          _head + "\tAyuMessages::CacheViewed(this, sliceFromServer);\n")

print("Patch applied")
