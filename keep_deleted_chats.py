"""Патч для AyuGram (форк 889cah4f): удалённые чаты остаются в списке,
удалённые сообщения показываются прямо в чате. Запускается при сборке на GitHub."""
from pathlib import Path

SRC = Path(__file__).resolve().parent / "Telegram" / "SourceFiles"


def patch(name, old, new):
    path = SRC / name
    text = path.read_text(encoding="utf-8")
    if new in text:
        return
    if text.count(old) != 1:
        raise SystemExit(f"Патч не подходит: {name}: {old[:60]!r}")
    path.write_text(text.replace(old, new), encoding="utf-8")


H = "ayu/data/deleted_injector.h"
CPP = "ayu/data/deleted_injector.cpp"

patch(H, "class History;\n",
      "class History;\nclass PeerData;\n\nnamespace Main {\nclass Session;\n} // namespace Main\n")
patch(H, "void markInjectedAsDeleted(not_null<History*> history);\n",
      "void markInjectedAsDeleted(not_null<History*> history);\n"
      "void RememberKeptChat(not_null<PeerData*> peer);\n"
      "void ForgetKeptChat(not_null<PeerData*> peer);\n"
      "void RestoreKeptChats(not_null<Main::Session*> session);\n")

# пустой чат тоже получает удалённые сообщения
patch(CPP, "|| minId <= 0\n", "|| (minId <= 0 && !slice.isEmpty())\n")
patch(CPP, "} else if (history->owner().message(peer->id, id)) {",
      "} else if (const auto existing = history->owner().message(peer->id, id)\n"
      "\t\t\t; existing && existing->mainView()) {")
patch(CPP, '#include "main/main_session.h"\n',
      '#include "main/main_session.h"\n'
      '#include "data/data_histories.h"\n'
      '#include "data/data_user.h"\n\n'
      '#include <QtCore/QFile>\n'
      '#include <QtCore/QJsonDocument>\n'
      '#include <QtCore/QJsonObject>\n')

BLOCK = r'''
namespace AyuMessages {
namespace {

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
		account.insert(id, data);
	} else {
		account.remove(id);
	}
	root.insert(self, account);
	auto file = QFile(u"./tdata/ayu_kept_chats.json"_q);
	if (file.open(QIODevice::WriteOnly)) {
		file.write(QJsonDocument(root).toJson());
	}
}

} // namespace

void RememberKeptChat(not_null<PeerData*> peer) {
	UpdateKeptChat(peer, true);
}

void ForgetKeptChat(not_null<PeerData*> peer) {
	UpdateKeptChat(peer, false);
}

void RestoreKeptChats(not_null<Main::Session*> session) {
	const auto self = QString::number(session->userId().bare);
	const auto account = ReadKeptChats().value(self).toObject();
	for (auto i = account.begin(); i != account.end(); ++i) {
		const auto data = i.value().toObject();
		const auto bare = i.key().toULongLong();
		if (!bare) {
			continue;
		}
		const auto user = session->data().user(UserId(uint64(bare)));
		if (!user->isLoaded()) {
			user->setName(
				data.value(u"first"_q).toString(),
				data.value(u"last"_q).toString(),
				QString(),
				data.value(u"username"_q).toString());
			user->setAccessHash(
				data.value(u"hash"_q).toString().toULongLong());
			user->setLoadedStatus(PeerData::LoadedStatus::Normal);
		}
		const auto history = session->data().history(user->id);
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
      "\t\tAyuMessages::RestoreKeptChats(this);\n"
      "\t});\n\n"
      "\t// Load current userpic and keep it loaded.\n")

print("Патч применён")
