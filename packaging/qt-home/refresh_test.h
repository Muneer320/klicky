// The test executable doubles as the CLI child. Never launch a real engine.
#include <QEventLoop>
#include <cstdio>

static int fixture(const QStringList &args) {
    if (args == QStringList{"diagnostics"})
        std::puts(R"({"process_id":1,"snapshot":{"sound_pack":"A","volume":0.5}})");
    else if (args == QStringList{"list"})
        std::puts("A\nB");
    else if (args == QStringList{"status", "--json"})
        std::puts(R"({"schema_version":1,"running":true,"sound_pack":"A","packs":["A","B"],"paused":false,"volume":0.5})");
    else if (args == QStringList{"audio", "status"})
        std::puts(R"({"schema_version":1,"manual_paused":false,"requested":{"mode":"system_default"},"availability":"available"})");
    else if (args == QStringList{"switch", "--live-only", "--", "B"})
        return 1;
    return 0;
}

int main(int argc, char **argv) {
    QCoreApplication app(argc, argv);
    if (argc > 1) return fixture(app.arguments().mid(1));

    Home home(app.applicationFilePath());
    auto waitForUpdate = [&] {
        QEventLoop loop;
        QObject::connect(&home, &Home::changed, &loop, &QEventLoop::quit);
        QTimer::singleShot(5000, &loop, [&] { loop.exit(1); });
        return loop.exec() == 0 && home.property("confirmed").toBool();
    };
    home.refresh();
    if (!waitForUpdate()) return 1;
    home.loadPacks();
    if (!waitForUpdate()) return 2;
    home.choosePack("B");
    if (!waitForUpdate()) return 3;
    const auto error = home.property("notice").toString();
    if (error != "The engine did not accept the change.") return 4;
    home.refresh(); // Same slot as the background timer.
    if (!waitForUpdate() || home.property("notice").toString() != error
        || home.property("pack").toString() != "A") return 5;
    home.togglePause();
    if (home.property("notice").toString() != "Applying change") return 6;
    if (!waitForUpdate() || !home.property("notice").toString().isEmpty()) return 7;
    return 0;
}
