import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:timetrack/engine.dart';
import 'package:timetrack/screens/chat.dart';
import 'package:timetrack/ui/theme.dart';

void main() {
  final at = DateTime.now();

  Future<FakeEngine> open(WidgetTester tester, {List<ChatItem> items = const [], String? initialText}) async {
    final e = FakeEngine()..chatValue = items;
    await tester.pumpWidget(MaterialApp(
        theme: monoTheme(), home: Scaffold(body: ChatScreen(engine: e, initialText: initialText))));
    await tester.pumpAndSettle();
    return e;
  }

  testWidgets('mine is right, the laptop is left, the newest is lowest', (tester) async {
    await open(tester, items: [
      ChatItem('a', 'photo.jpg', at, mine: true, file: true, size: 6160032, received: false),
      ChatItem('b', 'hello', at),
    ]);
    expect(find.text('photo.jpg  6.2 MB'), findsOneWidget);
    expect(find.textContaining('waiting'), findsOneWidget);
    final mine = tester.getTopLeft(find.text('photo.jpg  6.2 MB')), theirs = tester.getTopLeft(find.text('hello'));
    expect(mine.dx, greaterThan(theirs.dx));
    expect(theirs.dy, greaterThan(mine.dy));
  });

  testWidgets('sending clears the box, a failure keeps the text', (tester) async {
    final e = await open(tester, initialText: ' https://example.com ');
    e.sendTextValue = const CommandResult(0, 'network error');
    await tester.tap(find.byKey(const Key('send')));
    await tester.pumpAndSettle();
    expect(find.text('not sent: network error'), findsOneWidget);
    expect(find.text(' https://example.com '), findsOneWidget);
    e.sendTextValue = const CommandResult(0, null, waits: true); // asleep: it waits, which is fine
    await tester.tap(find.byKey(const Key('send')));
    await tester.pumpAndSettle();
    expect(e.sentTexts, ['https://example.com', 'https://example.com']);
    expect(find.text(' https://example.com '), findsNothing);
    expect(find.textContaining('not sent'), findsNothing);
  });

  testWidgets('text can be saved for later', (tester) async {
    final e = await open(tester, initialText: 'read this');
    await tester.tap(find.byKey(const Key('save-later')));
    await tester.pumpAndSettle();
    expect(e.commands.single.$1, 'later_add');
    expect(e.commands.single.$2, {'text': 'read this'});
    expect(find.text('saved for later on the laptop'), findsOneWidget);
    expect(find.byKey(const Key('save-later')), findsNothing); // only while there is text
  });

  testWidgets('files, links and entries have their buttons', (tester) async {
    final e = await open(tester, items: [
      ChatItem('f', 'a.pdf', at, file: true, canOpen: true),
      ChatItem('l', 'https://example.com', at),
      ChatItem('t', 'plain', at),
    ]);
    expect(find.byKey(const Key('open-t')), findsNothing);
    expect(find.byKey(const Key('copy-f')), findsNothing);
    await tester.tap(find.byKey(const Key('open-f')));
    await tester.tap(find.byKey(const Key('open-l')));
    await tester.tap(find.byKey(const Key('chat-pick')));
    expect(e.calls, ['chatOpen:f', 'chatOpen:l', 'chatPick']);
    await tester.tap(find.byKey(const Key('remove-t')));
    await tester.pumpAndSettle();
    expect(find.text('plain'), findsNothing);
  });

  testWidgets('files being sent show progress, and failures their reason', (tester) async {
    final e = await open(tester);
    expect(find.textContaining('nothing yet'), findsOneWidget);
    e.outboxValue = const [Outgoing('a', 'photo.jpg', percent: 40), Outgoing('b', 'big.iso', error: 'too large')];
    await tester.pump(const Duration(seconds: 1));
    await tester.pumpAndSettle();
    expect(find.text('sending 40%'), findsOneWidget);
    expect(find.text('too large'), findsOneWidget);
    await tester.tap(find.byKey(const Key('outgoing-remove-b')));
    await tester.pumpAndSettle();
    expect(e.outboxValue.single.id, 'a');
  });
}
