# Automatic vertical framing

`vertical` fills the 9:16 frame. `vertical_fit` always preserves the complete
source on a blurred canvas; it is available in the generation UI, REST settings
and MCP. `original` still keeps the source aspect ratio.

## Decision policy: fill first

A 16:9 picture shown whole in a 9:16 frame is a strip a third of the screen
tall between two blurred bands. Until November 2026 that strip was the safe
default: any shot without a close face, with people spread wide, with a line of
text the crop would cut, or whose analysis failed kept the whole frame, and a
clip that mixed such shots with crops was letterboxed from start to finish.
Ordinary talking heads, interviews, vlogs and gameplay came out small.

Now every shot fills the frame unless it is *content*:

- **face**: a confident subject. The tracked full-height crop follows it.
- **cover**: any other footage (no close subject, a group, a wide shot,
  b-roll, gameplay, a subtitled scene). A full-height 9:16 crop on the
  shot's subject: the face seen in half of the shot (the largest of a group),
  else the visible detail, which is the middle of the frame for most footage.
- **fit**: content, where the full width is what the viewer came for. Only
  this shows the picture small, and only for the shots that are content.

**What counts as content is read, not guessed.** Shape tests for "lines of
text" also fire on brick courses, window bars, shelves and posters; they sent
plainly filmed scenes to the letterbox. They are now only a hint. A shot that
hints at text has up to three frames read by the local OCR (Tesseract,
`media/screen_text.py`), and what is read decides (`scene_context.content_from_words`). The image ships
Tesseract's English data only, so this reads Latin script; text in other scripts is not recognised, and such
shots fill the frame:

| Read on the frame | Example | Layout |
|---|---|---|
| A page: 20 words or more, 6 or more outside the crop | slides, a desktop, a document, a tweet | fit |
| A card: 3 lines or more, 10 words or more, 4 or more outside the crop | a quiz card, a list, a comparison's labels | fit |
| The same card again (4 words shared with content already found in the clip) | the question before its answers appear, the card behind a close-up | fit |
| One or two lines | a subtitle, a lower third, a scoreboard | fills the frame |
| Nothing readable | walls, shelves, posters behind a speaker | fills the frame |

A chart or a slide on plain ground is content however few words it carries: one plain colour covers 60 % of a still
picture without faces, and its detail is wider than the crop (reason `drawn_picture`). Filmed footage never gets near that.

A block of lines that sits in one corner while the picture away from it moves
in half of the shot or more is not content: chat beside gameplay, a comment
feed over live footage. Its words are left out before the table above is
applied, so the shot fills the frame. The same block on a still picture is a
card. A fitted card or page is zoomed no further than the words read, the faces
and all detail measured in the shot, so a diagram or photo beside the text
stays in the window.

A cover shot without a face is centred on its action when the movement stays
in one part of the picture, else on the visible detail.

A cover shot with people goes where they are (`media/people_path.py`). Every
sample scores each position of the crop by the faces it would show whole, the
large ones most, and moving the crop has a cost. So it stands still while it
shows people, follows them when the camera or they move, and turns to others
only when that is worth the move. A still crop that does nearly as well wins.
A portrait on the wall counts for little beside larger faces and in full when
it is alone. Whether a face is a picture is not decided: at this resolution a
painting and somebody sitting still move alike.

**Mixed clips.** A clip that cuts between people and other footage is planned
shot by shot (`media/mixed_layout.py`). A shot the plan could not crop to one
subject can follow the diarized speaker, stack two people, or share a slightly
wider window; with `GAMING_LAYOUT=auto` a gameplay insert gets the gaming
layout. Each of these is laid over the scene plan for its own seconds only. A
shot with one confident subject keeps its tracked crop.

**Framing report.** The clip's sidecar records, per interval, the layout kind,
the reason, the source crop and the height of the sharp picture
(`vertical_layout.framing`, `media/framing_report.py`). The worker logs the
seconds spent under half height by reason. `WORKER_REVISION` (optional) names
the build in both.

Without a working OCR only a picture that does not move can be content (an
aligned paragraph, rows of small text, or a faceless still whose text the crop
cuts); moving footage always fills the frame. Empty, failed or partial analysis
fills the frame from the centre. Each clip reads at most 24 frames. In a clip
with more shots than that, a shot is judged by the frames of it that were read,
and one that nobody read fills the frame like the rest of the clip, unless the
clip is already known to show content.

Hysteresis only works towards the full frame: a fitted run shorter than 2.5 s
beside a frame-filling shot fills the frame too (nobody reads a document in
that time), and a clip is never letterboxed as a whole because parts of it are.

The same rule holds in the other layouts:

- **Interviews** (below): a wide shot, b-roll, a crowd or a group that cannot
  be divided into two panels fills the frame; only content read as above keeps
  the whole picture, and a glance at a contestant shorter than 2.5 s between
  two stretches of a card stays with the card.
- **Reactions**: when the source shows people in a wide shot, or nobody at all
  (a game, b-roll), a crop of it fills the source panel under the reactor.
  Only stretches the scene plan read as content show the whole source frame.
- **Talking heads**: a lone face too small or too low for the tight crop keeps
  the tracked full-height crop. It used to be "staged" at about 60% of the
  frame height on a blurred canvas. Three people in one shot are not a call
  gallery; only tiles on two rows or more (a call grid) are shown whole.
- **Gameplay** (`docs/gaming-mode.md`): spans without the camera were already a
  full-height crop of the middle of the picture.

A portrait picture set in a 16:9 frame (a Short re-published wide, between
blurred or decorated bars) is found by its two edges: they run the height of
the frame, stay put while the picture moves, and mirror each other about the
centre (`inner_picture`). A cover crop of such a shot is moved inside that
picture, so no strip of bar shows and the picture's own captions stay whole. A
still camera on a scene full of uprights has many such edges, not two, and is
left alone.

The planner logs intervals and decision reasons under `Vertical scene layout`.
Cuts are localized to the sampling interval (about 0.33 seconds); very short
shots and subtle edits can be missed. A cut between two dark or two busy shots
changes the picture no more than its own movement does. It is found by the
arrangement of light and dark instead (`_scene_cuts_from_shape`), and confirmed
at the full frame rate. A cover crop follows faces only, not
a ball or a player, so a wide sports shot shows the middle of the play.

## Text the source burns in

A cropped frame cuts a subtitle line at both ends, and a second caption layer
on top of the source's own is unreadable. `media/source_captions.py` reads the
cut clip while somebody speaks (16 moments, the whole frame: a creator's
captions sit at the top as often as at the bottom). Two readers vote per frame:
the OCR, which reads each frame three ways (as it is, inverted, and with only
its bright pixels as ink, for heavy display fonts), and a shape test for bold
outlined rows the OCR cannot read. What is written is compared with the words
spoken at that moment, allowing for the OCR's slips (a dropped accent, a
garbled letter, "507" for "50?").

A subtitle that is up for under a second is in none of the sampled frames. The
bottom strip is therefore watched four times a second for light glyphs with
dark edges arriving (`strip_jumps`), and the strongest arrivals are
read up to three times each, the strip alone and enlarged. Rows a subtitle
shares with a score bar or a title count as captions only where the subtitle
was read (`mixed`), and only those moments are painted. Up to five heights
("bands") are judged, at most three of them painted, and each is one of:

- **speech**: captions of what is said. Two frames whose line says the speech
  are enough, so captions that only appear on stressed phrases count. Single
  words (captions of one word at a time) count when the rows hold text for
  nearly all of the speech; an explainer's key words do not.
  How much of the speech they cover is measured by following the lines through
  the clip with the text detector, not only from the frames the OCR read.
- **text**: changing text that is not the speech. In the lower part of the
  frame and centred it is subtitles (a translation, a game's own lines); a few
  frames of it elsewhere is a prompt or a sign and is ignored.
- **static**: a label that says the same thing in most of the frames. (A
  subtitle line stays up for seconds, so two neighbouring frames often show the
  same one; the clip as a whole is what tells them apart.)

The render then does one of three things:

| The source's text | The layout | What happens |
|---|---|---|
| Captions of the speech, in 60% of speech moments or more | shows them whole: a Short, `original`, a fitted frame, or crops that hold every line (a portrait picture set in a 16:9 frame) | **Our captions are left off.** The hook title stays. |
| Captions or subtitles (speech, or subtitle-like text) that cannot carry the clip: cut by the crop, or whole but only there now and then | crops the width: a full-height crop, the panels of a split screen, the game panel under a streamer's camera, the source panel under a reactor | **They are painted out** of the cropped shots and ours are drawn for every line. Only the lines themselves are painted, while they are on screen. |
| A label, a document, a screen the video is about, captions that cover part of an uncropped clip | any | **Ours move clear** of the band. Nothing is painted. |

Whether a crop cuts the lines is measured, not assumed: the scene plan reports
the columns each full-height crop shows (`crop_windows`), and
`cut_intervals` compares them with the widest line that was read. Composed
layouts (stacked, game, reaction) always count as cutting.

Painting follows the lines (`media/caption_paint.py`). A small text detector
(PP-OCRv3, bundled, runs on the CPU; any script and style) looks at the caption
rows six times a second, and each line becomes a timed box a little larger than
its text. A line missed for a moment between two sightings stays painted, and
extra lines stacked on the ones that were read are found too. The box is filled
with a blur of the picture around it that leaves the text's own pixels out, so
there are no letters, no streaks, and a soft edge; shots without text are not
touched. The boxes are cut around the cameras the layout reports, and nothing
is painted when the text runs across a camera or, in a quarter of the moments
looked at, across a face; ours then move clear of the band instead.

It is kept to the strips at the top and the bottom where captions live; text in
the middle of the picture is painted only when it is a caption track (it says
the speech in 80% of speech moments or more). In a full-height crop ours then
take that row. Captions
the user edited are never left off. In the gameplay and reaction layouts, lines the picture still shows
(nothing was painted) keep the older rule: no caption for words written on the
screen (`media/screen_words.py`).

What this does not do: graphics that are part of the picture (a title, a logo,
a stat counter, a lower third, a word set next to a person) are cut by a 9:16
crop like the rest of the picture; a source caption that shows for a second
or less can fall between the sampled frames; and a motion-graphics explainer
whose text moves all over the frame is only cleaned where its text sits in a
caption strip.

## Framing by what a shot shows

`AIM_FRAMING` (default `auto`: for clips made with [Fleece](dynamic-edits.md#fleece); `on` for every clip, `off` for none; needs `OPENAI_API_KEY`) changes what happens to everything that is not a close
face. With it off, layouts are the same as before.

- **Subject.** `media/aim.py` shows a vision model a few frames of each shot and asks what it is about and where that
  is. The crop follows it. What does not fit the upright crop gets a wider window over a blurred copy of the picture,
  only as wide as it has to be. A crop that would show next to nothing for more than half a second (a camera tilting
  past a black shirt) is widened too, and so is a face, drawn or real, that is much wider than the crop. A still crop
  moves over a little for a face at its edge.
- **A second look.** The model then sees only the finished crops. Each shot where the subject is cut off or missing in
  about a third of them is aimed once more, on its own and with more frames (`aim_checked` in the log).
- **Two far apart.** Two people at either end of a wide shot (a pianist and a violinist) are not shown as the gap between them: the model is asked for the one who
  matters more, and where it names nobody all of it is shown (`aim_apart`).
- **Handwriting.** A page somebody writes on by hand is not cut through a column of it. Handwriting is not found as text, so the ink on a plain page is measured.
- **Painted panels.** A phone film between two painted or blurred panels is framed like one between black bars: by the two straight lines at the same distance
  from the sides (`aim_inside_bars`).
- **Video calls.** Three or more callers side by side get whoever talks large on top and everybody below. That needs two
  faces at the same moment in most of the clip; a gallery that only shows up for a second does not count.
- **Titles beside a speaker.** Big words next to somebody get their own panel above them, both as wide as the screen;
  a passage that runs under the speaker gets one below. One line that only repeats the captions is left out
  (`media/titles.py`). The speaker's panel follows somebody who walks.
- **Subtitles beside the speaker.** Films of interrogations and calls write what is said next to whoever says it, at any height.
  Every box of text in the clip is read and held against what is heard at that time. Six or more different spoken lines, in one
  colour, are subtitles: they are painted out over the whole picture (`source_captions.roaming_captions`) and ours carry the
  speech. Signs, maps and the key words of an explainer are not what is being said, and stay.
- **Titles across the middle.** A line at least 0.35 of the picture wide in its middle is a title, not a label: the window gets
  as wide as it needs.
- **Titles on a face.** A title that stays on screen over somebody and would be cut by the crop makes the speaker smaller until it is whole.
- **Small and alone.** A rocket, a plane or a golf ball with nothing but sky around it is a dot on a phone. `near.alone` finds the one thing that
  stands out from a plain picture, and the crop goes up to twice as close while it stays in there.
- **Giant words.** Letters at least 0.15 of the picture high that stay for several looks are a title even while they still grow (`aim.TITLE_GIANT`).
- **Written over a short shot.** A shot under 2.5 seconds usually fills the screen, because nobody has the time to read. Where words across it would be
  sliced by that, it stays whole.
- **Slides.** A drawing and its text on a plain background are taken apart and stacked large on the slide's own colour
  (`media/slides.py`).
- **Thin black edges** are cut off, also when only one of several cameras has them.
- **Small on a stage.** Somebody who stands alone in a wide shot gets the upright crop, not a wide window, and then a crop up
  to 1.5 times closer with the face in its upper third (`media/near.py`, `near shots` in the log). Only where the face is found in most
  looks, stays inside the closer crop, and no source pixel is made larger than 2.8 times.
- **Pages.** Four or more lines under each other that begin at one edge are a page: the crop holds all of it or becomes a wider window.
- **Games** seen through the player's eyes are cut around the crosshair. A result over the picture does not make the whole shot small, and
  the clip gets the gaming captions also when no camera was found. A camera panel narrower than 6 % of the frame is never taken: it is a portrait.
- **Panels are checked.** `media/layout_check.py` shows the finished stacked or gaming layout to the model. Shots where a panel shows hair,
  a wall, the audience, or a game character's portrait fall back to a plain crop; a layout that is wrong for most of the clip is not used.
  Stacked faces need somebody who talks: in a shot of 0.8 seconds or more without a word, the picture itself is shown.
- **Quick and dark editing.** The clip is read once at the full frame rate in a tiny size, and a hard cut counts when the arrangement of the
  picture is another one on both sides of it (`clear_cuts` in `media/exact_cuts.py`, `Cuts that only every frame shows` in the log). A dark dance
  film had 17 cuts in half a minute and three samples a second had found seven. Flashes, judder and falling confetti do not count. Half-second
  reaction shots get their own crop.
- **Filmed things with a label.** A product shot with a line of text in a corner fills the screen with the product; the label may be cut off.
- **A video's own subtitles** are found by their steady row in any script, also where the text cannot be read (`media/source_captions.py`), and
  painted out.
  Subtitles in the lower left corner, where every line begins at the same place, count as well.
- **Phone films between black or dark grey bars** fill the screen: the bars are measured per shot and cut away first.
- **Bars above and below** go as a whole when both are equally high and the picture meets them, also when they are a very dark grey, a
  face touches the edge or the face is large.
- **Sport.** Somebody who fills at least half of the height gets the upright crop. People a little farther away get a window 0.42 of the
  picture wide, and only what is small on the field half of it. Boards beside the field never make a window wider: writing counts there only
  where it stands still between two looks. A crop that misses its subject twice becomes a window 0.62 wide.
- **Instructions** of three or more lines, and any writing in a film without a word, are shown whole, not treated as a label.
- **Boards.** While a lecturer writes on a board, or explains what is on it, the crop gives way to a window that holds that part of the board
  and the speaker (at most 0.75 of the width; where they stand far apart, the board alone). It goes back to the speaker afterwards. The same goes
  for a wall, a sheet of paper or a screen in the room (`aim_boards`).
- **Sign language.** The window holds the head and both hands.
- **A screen on which one part is worked on.** A code editor or a page that would be shown whole is unreadable on a phone. What changes from
  second to second (typing, a selection, ink) tells where the work is done, and that part of the width is shown up to 2.4 times as large (`media/worked.py`). It stays
  whole where changing lines reach across it, such as subtitles burned into a spreadsheet lesson. Black bars beside a recording are never part of it.
- **A page somebody writes on.** The drawing and the equations beside it are shown together, up to three quarters of the width
  (`_with_what_it_is_about`), also where the subject alone would have fitted an upright crop.
- **Two who talk with each other.** An interviewer and the person who answers often stand so close that one upright crop holds both heads. Then it
  shows both (`_keep_company`, `aim_company` in the log) instead of the one the shot is said to be about.
- **Somebody who walks out of the picture.** Where the camera stands still and its subject leaves (a snooker player beside the table), an upright crop
  would stand at the edge and show the floor. If less than a third of the crop is left of them in a quarter of the looks, three quarters of the
  picture are shown instead (`_gone`), so the table stays and they come back into it.
- **Somebody who walks** keeps a moving crop on their face. Where a sentence was cut out and the person stands somewhere
  else afterwards, the crop jumps with the cut instead of gliding over.

Two more checks run whatever the switch says (`media/letterbox.py`): a news channel's bar, and the video's own subtitles
where they stand in the middle of the bottom rows in most of the clip, are cut off, unless faces need those rows. The
clip's own captions are then the only ones.

A failed or slow model call leaves the layout as it would be without it. A clip costs about 0.2 to 0.3 cents.

**AV1.** The OpenCV wheels open an AV1 file but have no decoder for it, so every look at such a video came back empty and it was framed
as if nobody was in it. All frame reads go through `media/capture.py`, which reads those files with ffmpeg (`video_read_with_ffmpeg`).

### A camera held in a hand

The model says about once a second who or what a shot is about. A camera held in a hand, or one that pans with a race, turns
further than that in between. `media/handheld.py` measures the turning twelve times a second on the corners of the picture that
do not move by themselves, follows every face through it, and keeps whoever the model named in the middle of the crop until it
names somebody else. Things without a face stay where the turning puts them; somebody the camera walks along with stays where
they are in the picture. In a shot of eight seconds and more the model is told with every frame what is said at that moment, so
it can tell the person who asks from the one who answers. This also works with a transcript that has no speaker labels.

Words that stay through one shot after the other (a "subscribe" sticker, the channel's slogan) do not make a shot small.

### Bars and captions at the bottom edge

What fills the whole width at the bottom is cut off, and the picture is laid out without it. A small speaker with a bar under
them then fills the phone. `letterbox.py` finds three such things:

- **A news bar** that stands under changing pictures (`ticker_from_frames`), or under one studio seen from one camera. In the second case most of the
  picture stands still too, and a headline across the frame gives the bar away (`headline_bar`): one line, nearly half as wide as the
  picture or wider, that never moves, on rows that never change.
- **Subtitles** in the middle of the lowest rows (`subtitles_from_lines`).
- **Captions that were read** and all stand in the lowest fifth (`source_captions.caption_strip`). The layout is then planned once more without
  those rows. A fancy type that the text detector often misses is found this way.

Nothing is cut where faces need the rows.

Lines that say now and then what is being said, in the middle or wherever they roam, are painted out over the whole clip
(`spoken_lines`), because ours say it as well. That holds for a few words in one strong colour at the lower edge, too (`_shouted`), and for a
creator who writes along in some passages only (`_passages`): at least three lines close together, in one row, centred, of one height and colour,
whose readable words are being said. The first line
of a card with a viewer's question is not such a line, although somebody reads it out (`_one_card`).

**A picture beside a speaker.** Where a photo, a screen or a chart is laid in next to somebody who talks about it, both used to be shown small. The model
is asked for the box of that picture (`aim_beside`, about 0.03 cents, for speakers who would be shown at 75% of the width or more, and for shots with two faces, because a portrait in the picture looks like a second speaker); the picture then gets the upper panel and the
speaker the lower one, both as wide as the screen. A face inside the picture is not taken for the speaker, and up to 18% of a tall picture may go. A photo or a film fills its panel up to its own edges, and up to 25% of it may
go for that (`titles._filled`): neither the wall around it nor a label under it is seen. What people read, such as a chart, keeps its margins.

### Words alone on a card, and a page beside a speaker

A number or a few words on a plain card ("404") are shown whole and as large as they fit, however short the shot is (`aim._card`).

A speaker with a page or a chart next to them gets two panels, the page above and the speaker below (`media/titles.py`). A single line on the
other side of the speaker, such as the channel's sign on the studio wall, does not count as part of the page.

### Split screens

Two films next to each other, such as two athletes, a fight and its commentators or two guests of a show, go one above the
other, whichever of the two was followed before. `media/two_films.py` finds them by the edges between them: straight, at the same
place in every look, around the middle of the picture, with movement on both sides. The vision model then confirms it (about
0.03 cents, only when such an edge was found), which keeps out menus, spreadsheets and board games. Each half is placed so that
the faces and everything that moves stay in, also in the look where somebody stands up, and so that a subtitle that runs
over both halves is left out. When one half is empty because the athlete has left, the other one gets the whole phone.
`aim_split_screens` in the log says what was found.

The halves need not be equally tall: a fight that has to be seen from head to foot gets up to 1200 of the 1920 rows, and those who
comment on it, down to the chest, the rest.

A still crop that stands in the gap between people, with none of them in it, is aimed once more with a note that says so
(`aim_between`). When the thing between them is chosen again, it stays.

### Rests of name plates

An upright crop can cut through what was laid over the wide video: the empty end of a name plate, half a ticker, a piece
of a channel's logo. `media/leftovers.py` draws the finished layout small, asks the vision model once where such a rest is
seen (about 0.05 cents), and takes the exact edge and the seconds it stands from the pictures. For that time the crop goes
closer, above the rest or beside it, as long as faces stay in the picture and it stays sharp. When a face already fills the
phone and no closer crop fits, the picture next to the rest is mirrored over it and blurred. A crop beside the rest may go in by
up to a third before that happens. Subtitles are left to the caption check, except in clips where nobody speaks: a line of
text at the bottom counts as a graphic there. A banner across the whole
width that the model names in one shot is looked for in the others, by its colours and its straight upper edge (`same_banner`): a news banner stands
under one shot after the other. Only shots that fill the phone with one crop are changed; `leftovers` in the log says what was found.

### Words beside a film

Some street quizzes show the film beside a flat panel with the question in big letters. `media/side_panel.py` finds that
panel and stacks the two: the words on top, the film full width under them.
Small lines count as the question as well when they are wide; a logo alone at the bottom of the panel does not.

## Interviews

A sit-down interview cuts between a wide two-shot and single close-ups. The two
people in the two-shot sit too far apart for one 9:16 crop, which used to make
that shot, and through the hysteresis above the whole clip, a letterboxed fit.
`backend/src/media/interview_layout.py` composes such clips shot by shot
instead (layout kind `interview`, logged as `Interview layout`):

- **pair**: two people of similar size, side by side, too far apart for one
  crop. Each gets a face-centred 1080×960 panel (face about a third of the
  panel, eyes near its upper third), stacked with the left-hand person on top.
  Three or four people in a row (a table, a booth, friends walking) are divided
  at the widest gap between them: the left-hand people share the top panel and
  the right-hand people the bottom one (reason `group`), so everyone is on
  screen once and the frame is full. A panel on someone at the frame edge stops
  at the neighbour's face. A face the frame itself cuts off is not a second
  person, and a third face seen in under three quarters of the shot (a
  passer-by) is left out when the row cannot be divided with it. So are the
  small faces around two clearly larger ones (portraits, onlookers, a camera
  inset): those two are a two-shot. A "face" that changes to under half its
  size and back is an inset and what surrounds it, and gets no panel.

  **When the panels are shown.** Inside one camera shot the layout changes between stacked and single as often
  as the picture does, without waiting for a cut (`_settle_pair`). The rules, in order:

  1. *Everyone once.* No face is ever inside both panels. If one is (a handheld camera closing in on one person,
     so both windows find the same head), that stretch is a single crop. This is never overridden.
  2. *Both sides in the picture.* A panel whose people are not found is kept only if its part of the picture is
     still the same place (compared on the cut probe's thumbnails): a person who turned away in a tripod shot is
     still sitting there, however long the detector loses them. If the picture there changed, the camera left them and the stretch is a single crop on
     whoever is on screen.
  3. *No flicker.* A person lost for at most 0.7 s in the middle of a two-shot, or 0.34 s at a cut, is a missed
     detection and the panels hold. Stacked panels shorter than 1 s between single crops stay single. With `AIM_FRAMING`,
     half a second or more of a single crop at a cut also stays: a camera that swings up to two people shows no
     split screen of their belts first.
  4. *On the moment.* Shots with two people are sampled again at 10 fps (clips up to 3 minutes), so a change lands
     within about three frames. The unknown time between two samples goes to the single crop: panels never run
     past the last sample that showed both sides, and start on the first that does.
  5. *The crop keeps its person.* A crop follows its face with the eased path; where that would leave the face
     more than 22 % of the crop away (a whip pan, someone crossing the frame), it follows the face directly. A
     single crop cut out of a two-shot starts from where its person was in the panels.
- **single**: one person, or two close enough to share a crop. A tight
  head-and-shoulders 9:16 crop (face about a quarter of the frame height).
- **cover**: footage without a close subject (a plate of food, a product, a
  street, a distant figure), five or more people, or a group that is not a row
  (faces of very different size). A full-height 9:16 crop on a steady
  face, however small, along the people of a moving shot (reason
  `people_in_front` when the only steady face is a small one behind them), on
  the part of a group that shares one crop, or else on
  the picture's subject (`focus_center`: edges and saturated colour per column,
  weighted towards the middle). The layout report lists it as `single` with
  reason `cover`.
- **fit**: content read off the frame (see the table above): a tweet, a
  document, a quiz card, a labelled chart or screenshot. A paragraph in a
  handheld shot of people is a sign behind them, not a graphic: the people are
  composed as usual.

People are face clusters that follow their person through a pan, and two
clusters that never appear together a face width or so apart are one person
who moved. A person needs two samples; a pair needs both people on screen
together in 30 % of the shot.

Crops follow their face with the tracked crop's dead-zoned spring (still on a
tripod, followed when handheld), never enlarge the source more than 2.25×
(2.6× for a panel kept clear of a neighbour sitting close), and keep headroom
for hair and caps. Every return to the same camera setup gets the same zoom.

Layouts switch only at edits. A full-rate 64×36 decode finds each cut on its
exact frame (straight cuts and one-to-three-frame whips, not pans or flashes),
including cuts the 3 fps analysis missed; a lasting change in how many people
are on screen also divides a shot, unless the one face left sits where one of
the pair sat: that is the same two-shot with someone turned away in profile, so
it stays stacked instead of swinging a tight crop to that edge of the room and
back. The graph decodes the source once: each
composition `trim`s its own time range and the pieces are joined with
`concat`, so the stored plan replays in the studio like any other.

It takes over only when a clip has at least 1.5 s of a real two-shot (a divided
group does not count: a three-host podcast keeps speaker framing), after the
reaction layout. Two low faces side by side with nothing else (webcam tiles)
keep the call stack. Clips without a two-shot (single talking heads, slides,
sports) keep the policy above. Diarized speaker cuts are not used in an
interview clip: both people stay on screen while the camera shows both.

## Reproduce the video checks

With backend dependencies installed and `ffmpeg`/`ffprobe` on `PATH`, run from
the repository root:

```sh
python scripts/validate_reframing.py --download --render --variants
python scripts/validate_reframing.py --render --variants --input /path/to/local.mp4
```

Use the backend virtualenv's Python. The first command uses local `yt-dlp` to
download nine publicly accessible samples: two basketball videos, a presenter,
a four-person interview, desktop browsing, a scientific diagram, a game,
pedestrians and animated dialogue. Source URLs are in the script; Wikimedia
file pages carry attribution and license details. Videos are not committed.

Five controlled variants exercise desktop/sports webcam overlays, portrait
footage, camera movement and presenter → desktop → sports → presenter cuts.
Local inputs can be added without persisting signed URLs. The supplied 28.1s
court clip was also analyzed, rendered and visually reviewed.

Artifacts go to ignored `temp/framing-validation/`:

- `index.html`: review gallery with playable outputs and source/output frames.
- `report.json`: expected layouts, previous/new fit fractions, intervals,
  measurements and analysis timings.
- `*-vertical.mp4`: actual 1080×1920 production renders.
- `*-contact.jpg`: five source/output comparisons per video.

The harness asserts expected layouts where labeled, checks output dimensions
and duration, and decodes every rendered frame. Unlabeled local, animated and
portrait cases require visual review; a successful encode is not a claim of
semantic correctness. The test corpus is a regression set, not an accuracy
benchmark over arbitrary videos.

Offline unit tests cover the decision boundaries, camera compensation,
distributed motion, similar-color edits, missed detections, decoder failure,
and scene boundaries. Real FFmpeg regression tests check source-edge retention,
audio, layout switches and immediate crop resets. A mobile Playwright test
checks selection and submission of `vertical_fit`.

## Validation run — 2026-10-23

All 15 cases (nine downloaded sources, five controlled variants and the supplied
clip) were rendered, fully decoded and visually reviewed. All 12 automatically
labeled layout checks passed. The supplied clip remained full-frame throughout;
the previous face-presence policy would have cropped it throughout. Basketball
practice changed from 22% to 100% full-frame, while the presenter and simulated
camera-pan presenter remained cropped. The mixed sequence selected crop → fit
→ fit → crop at the expected shot boundaries.

- Backend: 1,029 unit/integration tests passed in Linux with isolated PostgreSQL
  and Redis. Existing configured coverage gates passed (89.36%). The optional
  Whisper/Torch transcription runtime was not installed in this test container.
- Frontend: 396 tests passed; lint and TypeScript checks passed.
- Browser workflows: 33 passed, including the mobile framing selection and
  submitted payload. One existing settings font-selector keyboard-focus test
  failed (`font info stays open in a real selector and preserves the selected
  font`). No font-selector implementation was changed for this feature.
- Native Windows: all 40 focused context/render regression cases passed with
  local OpenCV, FFmpeg and ffprobe.

These results do not exercise paid transcription/LLM providers or measure
semantic accuracy beyond this corpus.

When integrating reaction layouts, detected context risks take priority over
inset stacking. Crop-safe shots retain reaction layouts and their higher-detail
face pass; missing context evidence retains the existing reaction fallback.

After rebasing onto the reaction/speaker-layout changes on main, all 944 backend
unit tests passed. The focused context/reaction/render suite passed all 55 tests.
