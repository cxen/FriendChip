// Parameter help — inline concept icon → click-to-expand popover.
//
// Each in-scope settings control carries a small SVG glyph
// (<button class="param-icon" data-param-help="KEY">) whose KEY indexes PARAM_HELP
// below. Clicking the glyph opens a single shared popover showing a larger version of
// the same diagram (from icons/param-icons.svg) plus a short explanation.
//
// Adding a parameter: add a `data-param-help="key"` button in index.html and a matching
// entry here. `icon` must be a <symbol id> present in icons/param-icons.svg. A
// test in the maintainers' suite enforces that mapping both ways.
//
// Every entry also says WHY the setting exists, in `why`: one or two plain sentences
// for someone who does not read code (what goes wrong without it, or when a user
// would change it). It is plain text, not HTML, and comes AFTER `body`: the
// `friendchip describe` reader takes `title`, `body` and `why` in that order and
// stops at the first field it does not know. A default is stated in `body` only, where the
// default-matching rule reads it. The wiki's Settings Reference is generated from
// these entries at publish time (scripts/build_settings_wiki.py).

const SPRITE = "/static/icons/param-icons.svg";

// key -> { icon: <symbol id without leading #>, title, body (trusted HTML), why (plain text) }
export const PARAM_HELP = {
  // ── Notifications ─────────────────────────────────────────────────────────
  "notif-backend": { icon: "ic-source", title: "Notification services",
    body: "A service sends when it is ticked here and its own switch below is on. Unticking one keeps its settings. Untick all to turn notifications off.",
    why: "A run can take hours; a message as each stage finishes saves you checking the terminal. Pick the services you actually read." },
  "notif-email-transport": { icon: "ic-source", title: "Email transport",
    body: "<strong>SMTP</strong> connects to a relay you name. <strong>sendmail</strong> hands the message to this machine's own mail binary (no host, port or credential) — use it when the relay refuses socket clients, as many cluster relays do.",
    why: "Mail relays differ: some take a direct connection with a login, others, common on clusters, take mail only from the machine's own mail program." },
  "notif-sendmail-path": { icon: "ic-source", title: "sendmail path",
    body: "The local mail binary, normally <code>/usr/sbin/sendmail</code>. sendmail transport only.",
    why: "The sendmail transport has to find this machine's mail program, which sits somewhere else only on unusual systems." },
  "notif-discord-webhook-env": { icon: "ic-toggle", title: "Webhook URL env var",
    body: "Environment variable holding the Discord webhook URL. Recommended: the URL never reaches the config file.",
    why: "Anyone holding a webhook URL can post to your channel, so reading it from the environment keeps it out of a config file that may be copied or shared." },
  "notif-discord-webhook": { icon: "ic-threshold", title: "Webhook URL (plaintext)",
    body: "Stored <strong>in plaintext</strong> in the config. Anyone holding the URL can post to the channel. Prefer the environment variable.",
    why: "For a quick setup where an environment variable is impractical, at the cost of keeping the secret in the config file." },


  "notif-email-to": { icon: "ic-toggle", title: "Recipients",
    body: "One or more addresses, comma-separated. Stored in the config.",
    why: "Who receives the stage mails." },
  "notif-email-from": { icon: "ic-threshold", title: "From address",
    body: "Must be an address the relay will send as. Anything else fails SPF/DMARC and lands in spam without a bounce — check the mailbox after <code>notify test</code>.",
    why: "Relays deliver mail only from addresses they may send for; any other sender is quietly treated as spam." },
  "notif-smtp-host": { icon: "ic-toggle", title: "SMTP host",
    body: "Your institution's mail relay. Mail stays inside the institution only when the relay and every recipient are institutional.",
    why: "The SMTP transport needs a relay to hand each mail to." },
  "notif-smtp-port": { icon: "ic-bits", title: "SMTP port",
    body: "<strong>587</strong> STARTTLS (default), <strong>465</strong> implicit TLS, <strong>25</strong> plain internal relay. STARTTLS is asked for on every port but 465 while it is on, and a relay that does not offer it fails the send: a plain relay on 25 needs STARTTLS off.",
    why: "Relays listen on different ports for different kinds of encryption, and this must be the one your relay uses." },
  "notif-smtp-user-env": { icon: "ic-toggle", title: "Username env var",
    body: "Environment variable holding the SMTP username. Leave it unset if the relay needs no login.",
    why: "Many relays ask for a login before they send; reading the name from the environment keeps account details out of the config." },
  "notif-smtp-password-env": { icon: "ic-threshold", title: "Password env var",
    body: "Name of the variable only. The password is <strong>never</strong> written to the config.",
    why: "The relay password is a secret, so it is read from the environment when a mail is sent and never stored." },
  "notif-smtp-ca-bundle": { icon: "ic-toggle", title: "CA bundle (PEM)",
    body: "Blank = the system trust store. Set it only for a relay whose certificate comes from a private institutional CA. Whenever the connection is encrypted (port 465, or STARTTLS on) the certificate and hostname are verified; with STARTTLS off on any other port nothing is encrypted, so nothing is verified.",
    why: "A relay whose certificate comes from your institution's own authority is not in the system's trusted list, and the connection is refused without this." },
  "notif-email-attachment-budget": { icon: "ic-threshold", title: "Attachment budget",
    body: "The largest a whole mail may be, in MiB, as sent: figures grow by about a third when encoded. Relays often cap a message at 10–25 MB, so set it a little under yours. Figures that do not fit are listed by path. The summary is always sent.",
    why: "A relay rejects a mail over its size limit outright, summary and all; this keeps each mail under the limit by leaving figures out." },

  "slurm-repo-dir": { icon: "ic-source", title: "HPC repo parent dir",
    body: "The directory <strong>containing</strong> the FriendChip checkout: <code>/home/you</code> for <code>/home/you/FriendChip</code>.",
    why: "The cluster jobs run FriendChip from its checkout on the cluster, so the scripts must know where that is." },
  "slurm-share-roots": { icon: "ic-source", title: "Share roots",
    body: "The same share's mount point here and on the cluster. The cluster path of every experiment is then derived by swapping the prefix. An explicit HPC experiment path wins.",
    why: "One experiment folder has a different path on your computer and on the cluster; with both mount points the cluster path is worked out instead of typed for each experiment." },

  // ── Bio2TIFF ──────────────────────────────────────────────────────────────
  "bio-digitizer-bits": { icon: "ic-bits", title: "Digitizer bits",
    body: "Bit depth of the raw data. <strong>8</strong>- and <strong>12</strong>-bit data are scaled up to the 16-bit range of the exported TIFFs; <strong>16</strong> is written as read. Changing it re-exports every frame at the next run.",
    why: "Cameras record 8, 12 or 16 bits per pixel and the exported TIFFs are always 16-bit; this says how far to scale the raw values to fill that range." },
  "bio-fluorescence-is-expression": { icon: "ic-brightness", title: "Fluorescence is expression",
    body: "For one strain whose every cell carries the reporters. Phase is segmented and tracked, and cells are <strong>not</strong> sorted into GFP and mCherry. Each other channel is measured per cell (<code>intensity_mean_&lt;channel&gt;</code>) with its backgrounds. Every channel is exported unstretched. Not together with <strong>One strain is not fluorescent</strong>: segmentation refuses the pair. Changing it means re-exporting and re-running from segmentation.",
    why: "Some experiments measure how much a reporter is expressed instead of using colour to tell strains apart; this switches FriendChip from sorting cells by colour to measuring each cell's fluorescence." },
  "bio-nonfluorescent-strain": { icon: "ic-palette", title: "One strain is not fluorescent",
    body: "For a co-culture where only one strain carries a fluorophore. In the sample sheet, write the other strain's name without one (<code>StrainA-mCherry + StrainB</code>). Its cells are the Phase cells the labelled strain's colour does not mark, stored as the channel <code>NonFluor</code>. No second colour is needed; one you acquired anyway is never used to tell the strains apart. The two <strong>Derive … from Phase</strong> switches and the identity rule are then not read. Not together with <strong>Fluorescence is expression</strong>: segmentation refuses the pair. Changing it means re-running from segmentation.",
    why: "Without this, a strain with no colour of its own cannot be told from the labelled one, and segmentation refuses the position." },
  "bio-contrast": { icon: "ic-brightness", title: "Contrast adjustment",
    body: "Stretches each frame on its own during export (0.1–99.9 percentile; Phase on its centre third, then gamma 0.6). Exported fluorescence then loses the camera's intensities, and frames cannot be compared. Off (default), the TIFFs keep the camera's counts. Changing it re-exports.",
    why: "Makes dim channels easy to see when you open the exported TIFFs yourself. The image stages stretch each frame as they read it, so the masks are the same either way; leave it off to keep the camera's intensities in the TIFFs." },
  "bio-channel-names": { icon: "ic-palette", title: "Channel names",
    body: "The fluorophore each channel holds, not the microscope's filter label. Blank takes it from the sample sheet (<code>StrainB-mTomato</code> → <code>mTomato</code>). Type a name when the sheet cannot tell: a channel with no name cannot be exported, and naming one ticks it.",
    why: "Results, colours and figures follow the fluorophore a channel holds, and the microscope's filter label does not say which one that is." },
  "bio-channels": { icon: "ic-palette", title: "Export",
    body: "Whether this channel is written out as TIFFs. Untick one to leave it out; it stays unticked when you scan again.",
    why: "Not every acquired channel is needed; leaving one out saves export time and disk space." },
  "bio-groups": { icon: "ic-positions", title: "Position groups",
    body: "Mark-and-Find groups from the file, with the positions and frames to export from each.",
    why: "A file can hold several groups of positions, and you may want only some of them, or only part of the timelapse." },

  // ── Crop / Stabilisation ──────────────────────────────────────────────────
  "crop-rect": { icon: "ic-crop", title: "Crop rectangle",
    body: "The region kept from every frame.",
    why: "The camera sees more than the chamber; cropping to it keeps the surroundings out of every later stage and makes them faster." },
  "crop-chamber": { icon: "ic-crop", title: "Chambers",
    body: "<strong>Add chamber</strong> cuts the image into up to 99 chambers. Each has its own rectangles and is its own position, such as Pos02-02; the whole image is no longer analysed. Rectangles already drawn become chamber 1. <strong>Remove chamber</strong> keeps the other numbers. Their crops may not overlap.",
    why: "When one field of view shows two chambers, one crop mixes them: depth, neighbour density and backgrounds would run across the wall between them." },
  "crop-rotation": { icon: "ic-crop", title: "Rotation",
    body: "Turns the image about its centre before the crop, in degrees (positive = counter-clockwise, at most 10 either way; 0 = none). Draw the rectangles on the turned image. One reaching into an empty black corner is refused. Changing the angle later re-runs every stage from denoising and segmentation on.",
    why: "A chip placed slightly off-axis shows its chambers tilted, and a rectangle cannot follow a tilted chamber: it either cuts the chamber or takes in the wall and the next chamber; depth from the opening is only right along a straight chamber." },
  "stab-rect": { icon: "ic-stabilise", title: "Stabilisation rectangle",
    body: "A static feature (e.g. a chip wall) used to align frames and cancel drift. Must not overlap the crop.",
    why: "The stage drifts slightly during a long timelapse; aligning every frame on a feature that does not move keeps each cell in place so it can be tracked." },

  // ── Data Selection ────────────────────────────────────────────────────────
  "data-positions": { icon: "ic-positions", title: "Positions",
    body: "Positions processed by every stage <strong>after</strong> export. Export takes its positions from the Position groups on the Bio2TIFF page, and an export, or a save of those groups, ticks every exported position here again: untick positions here after exporting.",
    why: "Drops a position with a problem, such as an empty or damaged chamber, from every later stage without exporting again." },
  "data-channels": { icon: "ic-palette", title: "Channels",
    body: "The experiment's channels: what export writes and segmentation reads. Tracking and lineage take the strain channels among them unless their own channel lists say otherwise. With <i>Fluorescence is expression</i> on, a reporter channel is exported and measured per cell but not segmented or tracked.",
    why: "Sets which exported channels the pipeline works on, so an unused channel costs no time." },
  "data-splits": { icon: "ic-splits", title: "Timelapse splits",
    body: "Named segments, analysed separately (e.g. baseline 1–26, starved 75–382). A blank end runs to the frame before the next split. Frames outside every split are dropped. Empty = one segment. A row with no name or start, or starting outside the exported frames, is not saved.",
    why: "Experiments often change the medium partway through and cells behave differently in each period; splitting the timelapse keeps those periods from being averaged together." },

  // ── Denoising ─────────────────────────────────────────────────────────────
  "denoise-channels": { icon: "ic-palette", title: "Denoising channels",
    body: "Channels to denoise. Unticked channels are still copied (cropped, unremapped) so later stages get every channel. Untick all to skip the stage. A denoised fluorescence channel is not quantitative: use it for segmentation only.",
    why: "Noisy fluorescence can break cells apart or merge them in segmentation; denoising only the channels that need it saves time." },
  "denoise-method": { icon: "ic-denoise", title: "Method",
    body: "<strong>Wavelet</strong> (default), <strong>TV</strong>, <strong>bilateral</strong> or <strong>non-local means</strong>. All CPU.",
    why: "Different kinds of noise respond to different filters, so you can try another when one does not help." },
  "denoise-wavelet": { icon: "ic-denoise", title: "Wavelet",
    body: "<strong>Strength</strong>: how hard coefficients are shrunk. <strong>Mode</strong>: hard or soft thresholding.",
    why: "How strongly the wavelet filter smooths: too little leaves the noise, too much blurs cell edges." },
  "denoise-tv": { icon: "ic-denoise-tv", title: "TV-Chambolle",
    body: "Favours flat regions. <strong>Weight</strong>: smoothing strength, above 0; a save refuses 0 or below, at which every frame would fail. <strong>Eps</strong>: stopping tolerance.",
    why: "How strongly this filter flattens noise; too strong a setting erases the thin gaps between cells." },
  "denoise-bilateral": { icon: "ic-denoise-bilat", title: "Bilateral",
    body: "Edge-preserving. <strong>σ color</strong> weights by intensity similarity, <strong>σ spatial</strong> by distance, above 0; a save refuses 0 or below, at which every frame would get NaN pixels.",
    why: "What the filter treats as noise and what as a real edge, so cell outlines stay sharp." },
  "denoise-nlmeans": { icon: "ic-denoise-nlm", title: "Non-local means",
    body: "Averages similar patches. <strong>h</strong>: strength. <strong>Patch size / dist</strong>: the patch search, each at least 1; a save refuses less (a distance of 0 leaves every frame unchanged).",
    why: "How strongly the filter averages and how far it looks for similar patches; a wider search is slower." },

  // ── Segmentation ──────────────────────────────────────────────────────────
  "seg-use-denoised": { icon: "ic-source", title: "Use denoised images",
    body: "Segment the denoised images. Run denoising first, and again after changing its method or settings: older images are refused. With none at all, the raw TIFFs are read. The identity rule then reads denoised fluorescence, which is not quantitative. Reporter readouts still read the raw TIFFs.",
    why: "For images too noisy for Omnipose to outline cells reliably. It changes the images the masks are drawn from, and the colour calls with them." },
  "seg-mask-threshold": { icon: "ic-overlap", title: "Omnipose mask threshold",
    body: "How much of Omnipose's distance field counts as cell. Default <strong>-2</strong>. Lower admits more: try <strong>-4</strong> (with tiling off) if patches of cells vanish for single frames. <strong>-5</strong> masks the empty chamber. Set per experiment; changing it re-segments.",
    why: "Omnipose sometimes drops patches of real cells for a frame; a lower cut lets more of each image count as cell, which keeps those cells." },
  "seg-presmooth-sigma": { icon: "ic-source", title: "Pre-smooth sigma",
    body: "Gaussian blur (σ, px) on the image Omnipose sees; nothing else reads it. <strong>0</strong> = off (default). Try <strong>0.7</strong> if whole frames collapse every few frames. <strong>1.0</strong> merges cells. 0–3; outside that it is clamped. Changing it re-segments.",
    why: "A slight blur can stop Omnipose from losing whole frames on grainy images, at the risk of merging neighbouring cells." },
  "seg-tile": { icon: "ic-source", title: "Tile frames",
    body: "On (default): each frame is cut into tiles normalised separately. Off: the whole frame at once — helps against single-frame patch dropouts.",
    why: "Omnipose adjusts brightness tile by tile; on some images that loses patches of cells, which working on the whole frame at once avoids." },
  "seg-min-size": { icon: "ic-grid", title: "Smallest object",
    body: "Omnipose drops any object with fewer pixels than this. An area in pixels, not scaled by the pixel size. Default <strong>30</strong>; <strong>0</strong> keeps every object. Changing it re-segments.",
    why: "Specks and slivers at cell junctions are not cells; on images at another magnification, the size that tells them from a cell is another one." },
  "seg-flow-threshold": { icon: "ic-overlap", title: "Flow threshold",
    body: "Omnipose drops a mask whose shape disagrees with the flow field it was drawn from by more than this. Default <strong>0</strong> = the check is off. On 12 crowded frames 0.4 gave no better masks for tracking and took 80% longer. Changing it re-segments.",
    why: "It can remove badly formed masks on images where Omnipose draws some; it is off because it did not help on crowded chambers." },
  "seg-model-phase": { icon: "ic-source", title: "Phase model",
    body: "The network that outlines cells in Phase. Blank = <code>bact_phase_omni</code>. The menu offers the models trained in this experiment and the other built-ins (<code>bact_fluor_omni</code>, <code>worm_omni</code>, <code>worm_bact_omni</code>, <code>worm_high_res_omni</code>, <code>cyto2_omni</code>). <code>bact_bf_omni</code> is a brightfield model by Lo et al. (2024), downloaded from Zenodo in its latest version; non-commercial use only. A model file of your own goes in the config, as a path from the experiment folder. Changing it, or retraining the file, re-segments.",
    why: "The built-in model was trained on other people's images; one trained on yours may outline your cells better." },
  "seg-model-fluorescence": { icon: "ic-source", title: "Fluorescence model",
    body: "As the Phase model, for the fluorescence images Omnipose segments. Blank = <code>bact_fluor_omni</code>. It is used only for the channels ticked under <strong>Use these settings on</strong>, which starts as Phase alone, so tick the fluorescence channel too; the threshold, tiling and the other settings here then apply to it as well.",
    why: "Under the Validated identity rule the fluorescence masks are the evidence for which strain a cell is, so a better model there can improve those calls." },
  "seg-preview": { icon: "ic-frames", title: "Segmentation preview",
    body: "One frame segmented at the settings on this page, beside the mask already saved for it. The same code as a run. The preview saves no mask; a setting you edit is saved as usual. Blank frame = the middle one. <strong>Correct…</strong> opens the masks in an editor.",
    why: "To see what a setting does to your cells before you segment a whole experiment with it." },
  "seg-training": { icon: "ic-source", title: "Train a model",
    body: "Trains the built-in Omnipose model further on your saved corrections of Phase, or of the fluorescence channels. Some corrections are held out, and the table compares both models on them. Nothing changes until you press <strong>Use</strong>; the next run then segments again. Aim for ten or more corrected frames, from several positions.",
    why: "When Omnipose keeps making the same mistake on your images, examples of the right cells can teach it better than any setting." },
  "seg-omni-channels": { icon: "ic-palette", title: "Use these settings on",
    body: "Channels the Omnipose settings here apply to, the models included; others keep the defaults. Default <strong>Phase</strong> only — on mCherry, -4 / untiled can mask a whole empty frame. Changing it re-segments.",
    why: "The tuned Omnipose settings help on Phase but can hurt on a fluorescence channel, so you choose where they apply." },
  "seg-derive-gfp": { icon: "ic-gfp-derive", title: "Derive GFP masks from Phase",
    body: "Phase is segmented, and the identity rule assigns each cell GFP or mCherry, or neither when it cannot tell. GFP's own Omnipose masks are never tracked; the Validated rule keeps them in <code>&lt;GFP&gt;_omnipose/</code> as evidence. Default on. Off = segment GFP directly.",
    why: "Omnipose on fluorescence tends to split cells where two strains touch; outlining cells on Phase and then deciding each one's colour gives whole cells there." },
  "seg-derive-mcherry": { icon: "ic-gfp-derive", title: "Derive mCherry masks from Phase",
    body: "The red channel's masks are the Phase cells called that colour, plus objects Phase missed (only in frames with enough called cells). Omnipose's own masks stay in <code>&lt;channel&gt;_omnipose/</code>. Needs the GFP option. Default on. Off: the channel is tracked from Omnipose's own masks, boundary-cleaned.",
    why: "Taking the second strain's masks from the same Phase cells means a cell is counted in one channel at most, never in both." },
  "seg-identity-rule": { icon: "ic-gfp-derive", title: "Identity rule",
    body: "<strong>Validated</strong> (default): mCherry when its mask covers half the cell or the cell's mCherry share passes the threshold, unless GFP's masks cover it. Unclear objects are unassigned. <strong>Mask coverage only</strong>: the mask must cover over 80%; misses unmasked interface cells. <strong>Plane</strong>: experimental, scored worse; not comparable with other runs.",
    why: "Cells where the two strains meet are the hardest to assign to a strain, and this chooses how that call is made." },
  "seg-plane-floor": { icon: "ic-overlap", title: "Plane floor",
    body: "Plane rule only. A cell carries a colour when its signal clears this fraction of the position's bright-cell reference. Neither colour = <strong>unassigned</strong>. Default 0.35.",
    why: "Under the Plane rule a cell too dim in both colours should not be forced into either strain; this sets how bright is bright enough." },
  "seg-min-corroborated": { icon: "ic-overlap", title: "Min corroborated cells",
    body: "In a frame with fewer called cells of a colour than this, no object outside the Phase cells is admitted to that channel. The strain's presence window runs from the first to the last frame whose count (9-frame rolling median) reaches it. Every identity rule reads it. Default 3.",
    why: "A stray mask on a channel with no cells would otherwise add false objects; asking for a few confirmed cells first stops that, and marks when each strain is present." },
  "seg-ratio-threshold": { icon: "ic-overlap", title: "Calibrated ratio threshold",
    body: "The calibrated share mCherry/(mCherry+GFP) above which a cell is called mCherry when the mCherry mask covers less than half of it. Under Validated, a cell no mask covers is unassigned between 0.5 and 0.9, whatever this says. 0–1; default 0.75.",
    why: "A cell the mCherry mask misses can still be clearly red in its own pixels; this sets how red it must be to count." },

  // ── Tracking & Lineage ────────────────────────────────────────────────────
  "track-channels": { icon: "ic-palette", title: "Tracking channels",
    body: "Channels to track. Empty = the strain channels: Phase is left out unless it is the only channel (no analysis reads Phase tracks on a co-culture). Tick Phase here to track it too, e.g. for the Tracking Viewer.",
    why: "Tracking costs time per channel, and the analyses need only the strain channels; add Phase only if you want to look at its tracks." },
  "track-method": { icon: "ic-momentum", title: "Tracking method",
    body: "<strong>PackTrack</strong> (default) reads from the Phase images where the pack moved, and solves each frame as a whole. It needs the Phase TIFFs, runs on the CPU and reads none of the settings beside it. <strong>STRACK</strong> links cells by overlap, then distance. Changing the method tracks again and replaces the tracks.",
    why: "In a packed chamber cells are pushed past each other's old places; following the motion in the images keeps fast cells near the opening." },
  "track-max-dist": { icon: "ic-distance", title: "Max distance",
    body: "Farthest a cell that overlaps nothing in the next frame may move and still be linked to a cell there. Cells whose masks overlap are linked first, at any distance. px; default 50. Tuned on images at 0.13 µm per pixel and not scaled by the pixel size.",
    why: "Cells move between frames; this bounds how far a cell may move and still be the same cell, so neighbours are not linked by mistake." },
  "track-max-angle": { icon: "ic-angle", title: "Max angle",
    body: "Division cone: a second daughter must lie within this angle of the mother's long axis. Ordinary links are not limited. °; default 30.",
    why: "A real division leaves the daughters roughly in line with the mother; limiting the angle stops a neighbouring cell being taken for a daughter." },
  "track-use-gpu": { icon: "ic-toggle", title: "Use GPU",
    body: "On (default): GPU when available, else CPU. Off: force CPU (~5× slower). Results are the same except on exact orientation ties — a reproducibility check, not a quality setting. Changing it does not re-track finished splits; to compare the two, re-run tracking with <code>--force</code>.",
    why: "The GPU makes tracking much faster; switching it off is for checking that a result does not depend on the device." },
  "track-momentum": { icon: "ic-momentum", title: "Momentum",
    body: "Bias links toward each cell's prior motion.",
    why: "Cells in a chamber are pushed along steadily; favouring links that continue each cell's motion picks the right cell in a crowd." },
  "track-momentum-weight": { icon: "ic-momentum", title: "Momentum weight",
    body: "Strength of the momentum bias: at most weight ÷ 10 off the link distance (5% at the default <strong>0.5</strong>), whatever the speed. <strong>0</strong> = no bias; turn Momentum off for the exact unbiased path. Up to <strong>10</strong>, where an aligned link's distance reaches zero.",
    why: "How much a cell's earlier motion counts when choosing where it went; too much can link a cell to the wrong neighbour ahead of it." },
  "track-division-area-band": { icon: "ic-momentum", title: "Division area band",
    body: "A division counts only when the daughters' areas sum to this range × the mother's. Default <strong>0.7, 1.3</strong>. Blank = angle rule only, which accepts neighbours as daughters in packed columns. Changing it re-tracks.",
    why: "Two daughters together are about the size of their mother; checking that stops a neighbour being taken for a daughter in a packed chamber." },
  "lineage-channels": { icon: "ic-palette", title: "Lineage channels",
    body: "Channels to build lineages for. Empty = the strain channels, as for tracking (Phase only when it is the only channel).",
    why: "Building lineages costs time per channel; narrow it when you need only some channels." },
  "lin-skip-cellprops": { icon: "ic-frames", title: "Skip cell properties",
    body: "Leave out per-cell size/shape/intensity for a faster export. Only for inspecting the tracks: every growth analysis needs these properties and refuses a table built without them. Turn this off and re-run lineage before the growth analyses.",
    why: "Measuring every cell makes lineage slow; skip it only to look at the tracks quickly, since the growth analyses need the measurements." },

  // ── Growth Analysis ───────────────────────────────────────────────────────
  "growth-calculate": { icon: "ic-fit", title: "Recalculate growth rates",
    body: "On: refit every window on every run. Off: reuse a channel's fitted table only when it was fitted with the current growth settings and the tracking table has not changed since; anything else is refitted. Off only saves time.",
    why: "Fitting growth rates takes time; reusing a fit nothing has changed since makes repeat runs faster without changing any result." },
  "growth-min-cells": { icon: "ic-frames", title: "Min cells / frame",
    body: "A position and channel with fewer cells than this (median per frame) keeps its rows but leaves every level statistic, and is named. In a dose split, a prototroph and an auxotroph sharing a position leave together when either is below it. Default 20; <strong>0</strong> = off.",
    why: "A position with a handful of cells gives an unreliable average yet counts as much as a full one; leaving it out of the comparisons keeps them fair." },
  "growth-splits": { icon: "ic-splits", title: "Restrict to splits",
    body: "Split names to analyse, comma-separated (for example <code>starvedDrug</code>). Blank = every split. Proximity and depth read this list too. The time series and radius sweep have their own. Single-cell analysis, data quality, the interaction model and lineage selection have none: they read every split growth analysis has cut, so one never selected here is skipped. Re-run the analyses after changing it.",
    why: "To analyse only the periods you are interested in, which saves time on a long experiment." },
  "growth-excluded-positions": { icon: "ic-frames", title: "Excluded positions",
    body: "One <code>Pos02: reason</code> per line. The position (both strains) leaves every per-level statistic, fit and summary figure; its own tables, figures and movies stay. Re-run the analyses after changing it.",
    why: "A position can be technically bad, for example a chamber that emptied, while its numbers look normal; this takes it out of the comparisons and records why." },
  "reporter-excluded-positions": { icon: "ic-brightness", title: "Reporter-only exclusions",
    body: "Only with <strong>Fluorescence is expression</strong>. One <code>Pos02: reason</code> per line. The position leaves every pooled reporter statistic and figure, which name it with the reason. Its growth, tracks and own reporter rows stay. For a fluorescence-only defect, such as a glow. Re-run the reporter analyses after changing it.",
    why: "A fluorescence problem at one position, such as a stray glow, can spoil its reporter readings while its growth is fine; this drops only the readings." },
  "growth-truncate-jump": { icon: "ic-truncate", title: "Truncate tracks at jumps",
    body: "On: end a track at its first area jump. Off (default): split it there and keep every usable segment.",
    why: "A sudden jump in a cell's area is usually a segmentation error; you choose whether to keep the parts of the track on both sides of it or end the track there." },
  "growth-pixel-size": { icon: "ic-scale", title: "Pixel size",
    body: "µm per pixel, for every channel. Default 0.13 (100× oil). <strong>Detect</strong> reads the source file's calibration.",
    why: "Turns pixels into micrometres, so cell sizes and distances are in real units; it depends on the objective and the camera." },
  "factor-group-by": { icon: "ic-ring", title: "Grouping factor",
    body: "The factor results are reported per (dose, medium, strain pairing…). <strong>Auto</strong>: the one treatment that varies in <code>Metadata.txt</code>, else the Mark-and-Find group names if they vary; refuses if two treatments do. <strong>None</strong> pools every position — only for a single-condition experiment.",
    why: "Results are compared between groups of positions, such as doses or media, and FriendChip needs to know which factor defines the groups." },
  "factor-dose-splits": { icon: "ic-splits", title: "Dose applied in splits",
    body: "Splits that actually received the treatment. Elsewhere a level label is just position-to-position variation — a noise floor. Blank = <strong>unknown</strong>, not none: the dose-response fit then runs on every split, and no prototroph and auxotroph are taken out together.",
    why: "The drug is often present for only part of an experiment; naming those splits keeps dose comparisons to the periods that actually had it." },
  "factor-dose": { icon: "ic-ring", title: "Dose factor",
    body: "The numeric axis for IC50, the Greulich fit and vs-dose views. <strong>Auto</strong>: the one varying numeric sample-sheet column with a unit (never a strains.csv property). <strong>None</strong> skips dose-response. A blank value is read as Auto.",
    why: "A dose-response fit needs a numeric dose; this names the factor that holds it." },
  "growth-min-frames": { icon: "ic-frames", title: "Frames per window",
    body: "Frames in each growth-rate window (at least 2), so changing it changes every rate. A track or jump-gate segment shorter than this gets no rate. Default 5.",
    why: "Each growth rate is fitted over a short run of frames: more frames give steadier rates but fewer of them, and lose the short tracks." },
  "growth-time-between": { icon: "ic-interval", title: "Frame interval",
    body: "Nominal acquisition interval (min), used when recorded frame times are missing. Also saved as lineage selection's copy, so the two stay equal. Default 5.",
    why: "Growth rates are per hour, so the time between frames has to be known wherever the microscope did not record it." },
  "growth-rsquared": { icon: "ic-fit", title: "R² threshold",
    body: "Minimum fit quality to keep a growth rate. <strong>0</strong> keeps all (default).",
    why: "A rate from a poor straight-line fit may be noise; this can drop such rates." },
  "growth-max-step-rate": { icon: "ic-fit", title: "Max step rate",
    body: "A frame-to-frame area change faster than this is a segmentation artefact; the track is split there (with Truncate tracks at jumps on, it ends there). Default 1.664 h⁻¹ (25-min doubling). <strong>0</strong> is not off: every change in area is then a jump.",
    why: "No cell grows faster than a certain rate, so a sudden jump in area means a segmentation error; this sets where that line is drawn." },

  // ── Growth Time Series ────────────────────────────────────────────────────
  "growthtime-min-frames": { icon: "ic-frames", title: "Min frames",
    body: "Keep a track only if it holds a growth window on at least this many frames, counted separately for the positive-only and signed curves and for each scope. Default 3.",
    why: "Very short tracks make the curves over time jump about; asking for a few frames of rates per track steadies them." },
  "growthtime-splits": { icon: "ic-splits", title: "Restrict to splits",
    body: "Splits to include, comma-separated. Blank = every split: it does not follow Growth Analysis's Restrict to splits, so give both the same list to analyse the same splits.",
    why: "To draw the time series for only some periods of the experiment." },

  // ── Growth Visualization & Statistics ─────────────────────────────────────
  "growth-movies-channels": { icon: "ic-palette", title: "Movie channels",
    body: "Channels to render growth-rate movies for.",
    why: "Rendering movies takes time; choose only the channels you want to watch." },
  "growth-expt-config": { icon: "ic-palette", title: "Cell types",
    body: "Which channel holds which cell type. <strong>Purple = prototroph</strong>, <strong>yellow = auxotroph</strong> (a second auxotroph indigo). Detected from the sample sheet; set only to override. <i>From the sample sheet</i> gives green/red only where the sheet names no roles.",
    why: "Colours and the analyses that compare strains need to know which channel is the prototroph and which the auxotroph; the sample sheet usually says, and this corrects it when it is wrong." },
  "growth-experiment-group": { icon: "ic-source", title: "Experiment group",
    body: "The group this experiment is compared within across experiments. Blank = derived: a strain-pairing folder takes its culture (<em>Prototroph + Auxotroph</em>), any other folder its own name.",
    why: "Experiments are compared only with others of the same kind; this names the kind when the folder name does not." },
  "growth-smoothing": { icon: "ic-smooth", title: "Smoothing",
    body: "Smooths per-frame growth rates in the movies: <strong>window</strong>, <strong>method</strong>, and minimum points per window.",
    why: "Per-frame growth rates are noisy, so a little smoothing makes the movies easier to watch; it changes no table." },
  "growth-brightness-scale": { icon: "ic-palette", title: "Brightness scale",
    body: "How growth maps to brightness in the growth and radius movies. <strong>Hybrid</strong> (default): each channel's 5–95 percentile, within 0–0.7 h⁻¹. <strong>Percentile</strong>: the same without that limit. <strong>Absolute</strong>: Range low/high as h⁻¹, comparable across movies; while it is still 5–95, 0–0.7 h⁻¹ is used. <strong>Legacy</strong>: pre-2026-09 renders.",
    why: "Growth rates vary a lot between experiments; this chooses between each movie's own brightness range, for contrast, and a fixed one, so movies can be compared." },
  "growth-skip-movies": { icon: "ic-source", title: "Skip movie rendering",
    body: "No growth-rate videos: the growth movies stage then does nothing. The summary figures are drawn by growth analysis either way, and the radius movies have their own switch.",
    why: "Movies take long to render and no number depends on them; skip them when you want only the tables and figures." },
  "growth-unfiltered-movies": { icon: "ic-source", title: "Unfiltered movies",
    body: "Also render, per position and split, a movie of every tracked cell in its strain's fixed colour, with no growth rate drawn: to check the segmentation and the strain calls against the growth movie beside it.",
    why: "A side-by-side check that the cells and their strain colours are right before you trust the growth colouring." },
  "growth-sig-metric": { icon: "ic-metric", title: "Significance metric",
    body: "<strong>Positive-only</strong> windows, <strong>signed</strong> (includes shrinkage), or <strong>both</strong>. Also the metrics the <code>growth_model</code> dose-response fit uses, which has no metric setting of its own.",
    why: "A shrinking cell can be real or a segmentation artefact; you choose whether the statistics count shrinkage." },
  "growth-sig-alpha": { icon: "ic-threshold", title: "Alpha",
    body: "Significance level of the pairwise tests: the <code>reject</code> column of Tukey, Dunn and Dunnett, and the letters built from Tukey. ANOVA and Kruskal–Wallis report p alone. Figure stars use fixed cut-offs (0.05 / 0.01 / 0.001). Between 0 and 1; default 0.05.",
    why: "How strong the evidence must be before two groups are called different." },
  "growth-sig-dormant": { icon: "ic-threshold", title: "Dormant threshold",
    body: "|growth| below this (h⁻¹) counts as dormant. Default 0.02.",
    why: "Separates cells that are barely growing from growing ones, to report the share that are dormant." },
  "growth-singlecell-filament": { icon: "ic-threshold", title: "Filament percentile",
    body: "Filamented = longer than this percentile of the zero-dose lengths, per channel. Needs a numeric grouping axis with a zero level: without one no filament share is reported, and the long-cell threshold is the measure to read. Default 95.",
    why: "A stressed cell can stop dividing and keep growing long; this sets how long counts as unusually long next to the zero-dose cells." },
  "growth-singlecell-long-cell": { icon: "ic-threshold", title: "Long-cell threshold",
    body: "Long = longer than this many µm; reports the biomass share in long cells. Absolute, so strains stay comparable. Default 4.08 µm.",
    why: "A fixed length works on any experiment, including one with no zero dose, and puts the strains on one scale." },
  "growth-singlecell-intensity": { icon: "ic-threshold", title: "Intensity analysis",
    body: "Also plot fluorescence intensity against dose and growth. Off by default: a constitutive marker's intensity tracks size, not a quantity. Turn on when fluorescence is a readout. With <i>Fluorescence is expression</i> on this is overridden: the reporters are drawn instead, whatever this says.",
    why: "Worth drawing only when fluorescence measures something: when it only marks a cell's strain, its brightness mostly follows the cell's size." },

  // ── Proximity & interface ─────────────────────────────────────────────────
  "radius-prefix": { icon: "ic-radii", title: "Base name",
    body: "Prefix of the radius sweep's tables, for example <code>&lt;prefix&gt;_raw_whole_chamber_&lt;split&gt;.csv</code> and <code>&lt;prefix&gt;_correlations_whole_chamber_&lt;split&gt;.csv</code>.",
    why: "The radius sweep's tables are named from it; change it only if you need other file names." },
  "radius-range": { icon: "ic-radii", title: "Radius range",
    body: "Smallest and largest radius swept, µm (default 1.3–26). The interface distances are always included.",
    why: "How growth relates to the cells around it depends on how far you look; sweeping a range of distances shows how that relation changes with distance." },
  "radius-step": { icon: "ic-radii", title: "Step",
    body: "Spacing between swept radii, µm (default 2.6).",
    why: "Smaller steps give a finer curve and take longer to compute." },
  "radius-tolerance": { icon: "ic-ring", title: "Radius snap tolerance",
    body: "How far (µm) a target radius may lie from a swept radius and still be read at it. The larger of this and one sweep step is used, so with the sweep step left at 2.6 µm it is the step. Default 1.",
    why: "Some summaries ask for a radius the sweep did not measure exactly; this lets the nearest measured one stand in." },
  "radius-splits": { icon: "ic-splits", title: "Restrict to splits",
    body: "Split names the radius analysis covers, comma-separated. Blank = every split. The interface movies and verify follow the same list.",
    why: "To run the slow radius analysis only on the periods you need." },
  "radius-distances-microns": { icon: "ic-distance", title: "Interface distances",
    body: "Distances (µm) at which proximity is measured. Each gets an <code>interface_both_&lt;R&gt;um</code> scope, and <code>interface_&lt;R&gt;um</code> when the sample sheet declares a prototroph and an auxotroph. A new distance needs its own Interface threshold, or the save is refused. Default <strong>5, 10, 15</strong>. Blank = whole chamber only.",
    why: "Defines what counts as near the other strain, so the cells close to it can be analysed apart from the rest of the chamber." },
  "radius-min-peak-correlation": { icon: "ic-threshold", title: "Min peak correlation",
    body: "A group's peak radius is reported only when its peak annulus correlation exceeds this. Default <strong>0.05</strong>, a noise floor; <strong>0</strong> = merely positive. A kept peak says only that the correlation cleared this floor.",
    why: "Almost any noisy curve has a highest point; this stops a peak that is only noise from being reported as a distance." },

  "interaction-frame-stride": { icon: "ic-frames", title: "Interaction model frame stride",
    body: "Fit on every Nth frame. Default 10.",
    why: "The model is slow to fit on every frame and neighbouring frames are much alike, so it fits on every Nth." },
  "interaction-ls-range": { icon: "ic-distance", title: "Screening length range",
    body: "Scan range for ℓ<sub>s</sub>, µm (default 1–50). The final fit may go from half the lower end to twice the upper. A fit at either limit is flagged <em>pinned</em> (not identifiable): widen the range if many are. An upper end not above the lower becomes ten times the lower.",
    why: "Bounds the distances the model tries for how far a neighbour's influence on growth reaches, so the fit stays among plausible values." },

  // ── Radius Movies ─────────────────────────────────────────────────────────
  "radiusmovies-threshold": { icon: "ic-interface", title: "Interface threshold",
    body: "A cell-frame is <strong>at the interface</strong> when the partner covers at least this share of its circle. One cut per distance (default <code>5: 0.1, 10: 0.2, 15: 0.3</code>), or one number for all. <code>interface_&lt;R&gt;um</code> applies it to the auxotroph only; <code>interface_both_&lt;R&gt;um</code> to both strains.",
    why: "Separates cells at the boundary between the strains from cells inside a patch of their own, so the two can be analysed apart." },
  "radiusmovies-skip": { icon: "ic-source", title: "Skip radius movies",
    body: "Don't render the interface movies.",
    why: "The interface movies are slow to render and only for viewing; skip them when you need only the numbers." },

  // ── Movies tab ────────────────────────────────────────────────────────────
  "movies-palette": { icon: "ic-palette", title: "Channel colours",
    body: "Colour, opacity and tint per channel. The text field takes any colour the movies read "
      + "(<code>#RRGGBB</code>, <code>rgba()</code>, <code>hsl()</code>, <code>white</code>…); one they cannot "
      + "(<code>oklch()</code>, <code>color()</code>) is marked, and the swatch's colour is saved instead. "
      + "<strong>Natural</strong> draws the channel untinted and unboosted — e.g. a plain Phase under tinted fluorescence. "
      + "<strong>Range</strong> (fluorescence only): the min drawn as black and the max as full colour, the same on every frame "
      + "and position. Blank = each frame stretched between its own darkest and brightest pixels, which for a dim channel "
      + "turns the background grey and its noise into speckle. The unit beside it (<code>range_unit</code>) says what the two "
      + "numbers are in: <em>counts</em> (raw counts for an image; counts above the paint background for cells) or "
      + "<em>pct</em>, percentiles 0–100 of the experiment's readings (every cell reading for cells; a sample of the crop's "
      + "pixels over a few frames of each position, for an image), turned into counts once per movie run over every position it renders. "
      + "Switching to pct with the fields empty proposes 99 and 99.9, a good start. To choose, read the histogram the preview "
      + "draws under the row (log scale, the experiment's readings, the min and max as lines with the counts they map): put "
      + "the min where the dark bulk ends and the max inside the bright tail. The preview also lists this frame's counts. "
      + "<strong>Blur</strong>: a blur in pixels before display "
      + "(1–2 calms a dim channel's speckle; 0 = none). "
      + "<strong>Paint</strong> (<code>paint</code>): <em>image</em> draws the frame's pixels; <em>cells</em> fills each "
      + "tracked cell with its reporter mean minus a background, read from the lineage table (nothing re-measured), "
      + "with the background (<code>paint_background</code>) <em>gap</em> (between the cells), <em>outside</em> "
      + "(beyond the crop rectangle), <em>local</em> (the cell-free pixels around each cell) or <em>band</em> (the "
      + "cell-free pixels at the cell's depth, across the chamber) named on every frame. Cells needs <code>fluorescence_is_expression</code>, a "
      + "lineage run, a crop/stab or LIF source, and a range, here in counts <em>above the background</em> (the preview "
      + "then lists the cells' readings); a cell with no reading is drawn grey. Where it cannot paint cells the "
      + "channel is drawn as its image and the frame and the preview say why.",
    why: "Each channel needs a colour and brightness that show its cells clearly next to the others." },
  "movies-preview": { icon: "ic-frames", title: "Preview",
    body: "One frame from the middle of the movie, drawn by the renderer itself with the live (unsaved) settings.",
    why: "To check colours and brightness on one frame before rendering a whole movie." },
  "movies-fps": { icon: "ic-interval", title: "FPS",
    body: "Playback frames per second. 1–120; default 30.",
    why: "How fast the timelapse plays: faster shows the whole experiment quickly, slower lets you follow single cells." },
  "movies-quality": { icon: "ic-brightness", title: "Quality",
    body: "Frame quality, 0–100; default 100.",
    why: "Higher quality gives sharper frames and larger files." },
  "movies-boost": { icon: "ic-brightness", title: "Boost factor",
    body: "Brightness multiplier for every channel except those drawn Natural. 1.0 = none; default 1.4.",
    why: "Fluorescence is often dim on screen; a boost makes the cells visible without changing any data." },
  "movies-layout": { icon: "ic-layout", title: "Layout",
    body: "<strong>Single</strong>: one file per position. <strong>Multipanel</strong>: positions tiled into one grid, from a TIFF source only; a LIF/ND2 source always writes one file per position.",
    why: "One movie per position is easier to inspect; a grid shows several positions side by side to compare." },
  "movies-source": { icon: "ic-source", title: "Source",
    body: "The exported TIFFs, or the raw LIF/ND2 directly.",
    why: "Reading the raw file directly makes movies before, or without, exporting TIFFs." },
  "movies-processing": { icon: "ic-source", title: "Processing",
    body: "Crop/stab applies to either source; denoising to TIFFs only (run denoising first).",
    why: "Without crop and stabilisation the movie shows the whole field and wobbles with the stage drift." },
  "movies-gpu-encode": { icon: "ic-source", title: "Encoder",
    body: "Auto: GPU (NVENC) when available, else CPU.",
    why: "A GPU encodes movies much faster where there is one; the CPU encoder works everywhere." },
  "movies-multipanel-grid": { icon: "ic-grid", title: "Multipanel grid",
    body: "Rows × columns, and which position fills each slot.",
    why: "Arranges the positions so that the ones you want to compare sit side by side." },
  "movies-timelapse-labels": { icon: "ic-splits", title: "Timelapse labels",
    body: "The condition shown on each frame. Each runs from its start frame until the next. Empty = the analysis splits. Single-cell analysis reads these start frames as the medium switches (size homeostasis leaves out cycles born within 3 h of one), so changing them changes its results.",
    why: "A viewer needs to know which medium the cells are in at each moment, which the analysis splits do not always say." },
  "movies-lif-frame-range": { icon: "ic-frames", title: "Raw-file frame range",
    body: "Start/end frames when reading the LIF/ND2. A blank start is the first frame and a blank end the last, so the end you give is kept; both blank renders every frame. A start below 1, or an end below the start, is refused with the reason.",
    why: "Rendering only part of a long acquisition saves time." },
  "movies-positions": { icon: "ic-positions", title: "Positions",
    body: "Positions to render. Blank = all selected.",
    why: "Rendering every position takes long; choose only those you want to watch." },

  // ── Optical Flow ──────────────────────────────────────────────────────────
  "of-mask-types": { icon: "ic-source", title: "Mask types",
    body: "<strong>binary</strong> (default) and <strong>shadow</strong> need the accessory_masks stage first; <strong>cp_masks</strong> comes from segmentation. <strong>outlines</strong> is retired and refused.",
    why: "The flow analysis needs to know where the cells are, and each kind of mask marks them differently." },
  "of-pairing": { icon: "ic-flow", title: "Pairing mode",
    body: "<strong>Paired</strong>: flow on the channel's images; the mask sets the low-speed cut and what the figures average over, and does not clip the stored field. <strong>Unpaired</strong>: flow on the masks.",
    why: "Flow on the real image follows the texture inside cells; flow on masks sees only the cells' outlines move." },
  "of-denoised": { icon: "ic-denoise", title: "Denoised method",
    body: "Denoised images to compute flow on (paired mode). Blank = raw TIFFs. A method with no matching denoised images (not run, or run with other settings) also reads the raw TIFFs, with a warning in the log.",
    why: "Image noise shows up as false motion, so denoised images can give a cleaner flow." },
  "of-save-viz": { icon: "ic-flow", title: "Save visualizations",
    body: "Write per-frame flow overlays and an MP4. Changing it makes the next run compute the flow again, not only the pictures.",
    why: "Pictures of the flow let you check by eye that it follows the cells; they cost time and disk space." },

  // ── OF Growth Rates ───────────────────────────────────────────────────────
  "grof-analysis-type": { icon: "ic-grid", title: "Analysis type",
    body: "<strong>Single</strong>: one rectangle, the ROI below (else the frame minus the Margin). <strong>Multi</strong>: the frame minus the Margin, plus full-height columns (Horizontal slices) and full-width bands (Vertical slices), each with a growth rate of its own; the ROI is not used.",
    why: "Growth can differ across the chamber; measuring strips as well as the whole shows where in the chamber it happens." },
  "grof-frame-interval": { icon: "ic-interval", title: "Frame interval",
    body: "Seconds between frames, to turn flow into a growth rate per hour. A fallback: where the export recorded every frame's time, each frame pair uses its own recorded interval. Blank = Growth Analysis's frame interval × 60.",
    why: "Flow is measured per frame, and turning it into a growth rate per hour needs the time between frames." },
  "grof-roi": { icon: "ic-crop", title: "ROI",
    body: "[x, y, width, height] in pixels, analysed as given in single mode. Blank, malformed or outside the frame: the whole frame minus the Margin, with a warning in the log.",
    why: "To measure only part of the image, such as one chamber." },
  "grof-hslices": { icon: "ic-grid", title: "Horizontal slices",
    body: "Full-height columns across the chamber's width, each measured on its own (multi mode), 1–10.",
    why: "Splitting the chamber into columns shows whether growth differs across its width." },
  "grof-vslices": { icon: "ic-grid", title: "Vertical slices",
    body: "Full-width bands along the chamber's depth, each measured on its own (multi mode), 1–10.",
    why: "Splitting the chamber into bands shows how growth changes with distance from the opening." },
  "grof-flux-line": { icon: "ic-crop", title: "Flux line depth",
    body: "Where biomass is counted as leaving: a fraction of the analysed height, in from the opening. Default 0.30, range 0–0.45; 0 = the edge. Below about 0.2 the rate is underestimated. Where the rectangles do not show which side the opening is on, flux is counted across all four edges.",
    why: "Cells leave the chamber through its opening; counting them a little way inside measures that loss more accurately than at the edge." },
  "grof-margin": { icon: "ic-crop", title: "Margin",
    body: "Pixels trimmed from each edge of the frame to make the analysed area (multi mode, or single mode with no valid ROI). A typed ROI is used as given. 0–200; default 30. Tuned on images at 0.13 µm per pixel and not scaled by the pixel size.",
    why: "Keeps the edges of the image, where cells are cut off by the frame, out of the measurement." },
  // ── Controls that had no help button ────────────────────────
  // Experiment
  "experiment-name": { icon: "ic-source", title: "Experiment name",
    body: "A label for you. It heads each stage notification. No analysis reads it.",
    why: "A readable name for messages, so you know which experiment a notification is about." },
  "experiment-notes": { icon: "ic-source", title: "Notes",
    body: "Free text about the experiment, kept in its config. Nothing reads it; it is for you.",
    why: "A place to keep what you want to remember about the experiment beside its data." },
  // Stages
  "seg-max-gpu-jobs": { icon: "ic-grid", title: "Segmentation max GPU jobs",
    body: "Ceiling on segmentation positions run at once on each GPU, for this stage only. <strong>0</strong> (default) = the Compute section's Max GPU jobs. Measured gains flatten past 6. Still a ceiling: the count run is sized to free VRAM, cores and RAM.",
    why: "Gives segmentation its own limit on how many positions share a card, apart from the other GPU stages." },
  "track-max-gpu-jobs": { icon: "ic-grid", title: "Tracking max GPU jobs",
    body: "Ceiling on tracking positions run at once on each GPU, for this stage only (default 12): tracking keeps gaining past the global 6. <strong>0</strong> = the Compute section's Max GPU jobs. Still a ceiling: the count run is sized to free VRAM, cores and RAM.",
    why: "Tracking keeps getting faster with more positions per card than other stages do, so it has a limit of its own." },
  // Chamber depth
  "depth-bin": { icon: "ic-scale", title: "Depth bin",
    body: "Width, in µm, of the bins of the growth-vs-depth profile (default 2). Bins start at the chamber opening, depth 0. It moves the profile only: the depth-growth correlations use every cell-frame unbinned.",
    why: "How finely the growth-against-depth profile is drawn: narrower bins show more detail but hold fewer cells each." },
  "chamber-width": { icon: "ic-crop", title: "Chamber width",
    body: "Nominal chamber width, in µm (default 60). No analysis or figure reads it: with the chamber depth it sizes the crop box a click on Crop/Stab seeds. The growth database stores it with the analysis settings, so two experiments that differ in it are listed as analysed differently.",
    why: "Lets the crop box start at the right size when you click on a chamber." },
  "chamber-depth": { icon: "ic-crop", title: "Chamber depth",
    body: "Nominal chamber depth, in µm (default 60). Depth 0 is the true opening: this number, counted from the closed end, adds back what the crop leaves out. A crop that stops short of the closed end places its cells too deep. It also sizes the seeded crop box.",
    why: "A crop rarely reaches the chamber's opening exactly, so the true depth is needed to measure each cell's distance from the opening." },
  // Lineage selection
  "lineage-selection-bins": { icon: "ic-metric", title: "Phenotype bins",
    body: "Histogram bins of the chronological and retrospective phenotype distributions and of the fitness landscape (default 20, at least 3), equal-width over each group's 1st to 99th percentile: the tails are left out of the selection strength and the landscape, and each level is binned on its own grid.",
    why: "How finely the trait distributions are divided; too fine leaves bins nearly empty." },
  "lineage-selection-min-tracks": { icon: "ic-threshold", title: "Min tracks per group",
    body: "A channel × level group with fewer tracks in the window than this is skipped and has no row (default 50; a test run uses 4).",
    why: "A selection estimate from a few lineages is mostly noise, so small groups are skipped." },
  "lineage-selection-boundary-margin": { icon: "ic-distance", title: "Boundary margin",
    body: "Edge band, in µm (default 5). The window ends before the first frame with more than 1% of its cells this close to an edge. A colony that reaches the edge within its first 10 frames is reported not applicable. At 0 or below, every group is.",
    why: "Once cells start leaving the image, lineages are cut off and the estimate is biased, so the analysis stops before then." },
  "lineage-selection-end-frame": { icon: "ic-frames", title: "End frame T*",
    body: "The last frame, by its absolute number, that a colony's window may reach. Blank (default) = the boundary margin alone. It can shorten a window, never lengthen one. It applies to every split, so a split that starts after it is left empty.",
    why: "To stop the analysis earlier than the edge rule would, for example before a medium change." },
  "lineage-selection-intensity": { icon: "ic-brightness", title: "Intensity phenotype",
    body: "Also measure selection on each track's mean fluorescence (off by default). Leave it off where the fluorescence only labels the strain. With <em>Fluorescence is expression</em> on it is ignored: each reporter is analysed instead.",
    why: "Selection on fluorescence means something only when fluorescence measures something about the cell." },
  // Data quality
  "dq-qc-positions": { icon: "ic-positions", title: "QC positions",
    body: "How many positions the checks run on. <strong>0</strong> (default) = all of them, the strong claim. A small number (3 is sensible) samples instead, the seed choosing which: fine for a re-run of data already checked once, not for a first pass.",
    why: "Checking every position is thorough but slow; a sample is enough to recheck data that was checked in full once." },
  "dq-qc-seed": { icon: "ic-positions", title: "QC position seed",
    body: "Chooses which positions are sampled when QC positions is above 0 (default 0). Unused when every position is checked.",
    why: "Makes a sampled check repeatable: the same seed picks the same positions." },
  "dq-parity-frames": { icon: "ic-frames", title: "Parity sample frames",
    body: "L2a: how many evenly spaced frames per position × channel are re-measured from the HDF5 mask stack and compared with the table (default 12). L2b draws its own sample of at most 6, because it reads the source TIFFs.",
    why: "Re-measuring a sample of frames from the masks shows the tables were built correctly, without redoing every frame." },
  "dq-parity-tol": { icon: "ic-threshold", title: "Parity relative tolerance",
    body: "L2a: the largest relative difference between a table value and its re-measured value that still counts as a match (default 0.001).",
    why: "A re-measured value can differ in its last digits through rounding; this sets what difference still counts as the same value." },
  "dq-montage-tracks": { icon: "ic-grid", title: "Montage tracks",
    body: "How many frame strips the visual montage draws in each split (default 8), shared across the channels (at least one each) and across highest-growth, lowest-growth, divided and flagged tracks. <strong>0</strong> draws none, so there is nothing to review. <code>friendchip status</code> warns until they have been reviewed (<code>friendchip montage-review</code>).",
    why: "Numbers can look fine while the cells are wrong; a few strips of real images let you see whether segmentation and tracking hold up." },
  "dq-min-track-frames": { icon: "ic-frames", title: "Min track frames",
    body: "L3: a track shorter than this many frames counts toward the fragmentation rate (default 5). The montage draws only tracks at least this long.",
    why: "Many very short tracks mean tracking keeps losing cells; this sets what counts as short." },
  "dq-id-switch-jump": { icon: "ic-distance", title: "ID-switch jump",
    body: "L3 ID-switch check: a centroid jump between consecutive frames larger than this multiple of the median cell radius is flagged (default 3).",
    why: "A cell does not jump across the chamber between frames, so a big jump flags a track that may have switched to another cell." },
  "dq-area-ratio": { icon: "ic-overlap", title: "Max area ratio",
    body: "L3 ID-switch check: an area ratio between consecutive frames outside [1/x, x] is flagged (default 4).",
    why: "A cell's area changes little from one frame to the next, so a large change flags a track that may have switched to another cell." },
  // Movies
  "movies-use-split-ranges": { icon: "ic-splits", title: "Condition label",
    body: "On (default): each frame is captioned with its condition from the timelapse labels, and a TIFF-source movie spans every frame. Off: no caption, and on a TIFF source the start and end frames choose the frames.",
    why: "A caption naming the condition makes clear what the cells are in at each point of the movie." },
  "movies-dark-background": { icon: "ic-layout", title: "Dark background",
    body: "On (default): the band around the image, with the header and the frame number, is black with light text. Off: white with dark text, for print. The image is the same either way, so the preview does not change.",
    why: "A dark band suits watching on screen; a white one suits print." },
  "movies-frame-range": { icon: "ic-frames", title: "Frame range",
    body: "First and last frame number, inclusive, as in the TIFF filenames. Blank = first, or last. A start below 1, or an end below the start, is refused. Read only with the condition label off and from a TIFF source. A range outside the acquisition writes no movie.",
    why: "To render only part of the experiment, which is quicker and gives a shorter movie." },
  // Optical flow
  "of-enabled": { icon: "ic-flow", title: "Enable optical flow",
    body: "Off by default: the pipeline skips the stage. On, it computes a dense flow field between consecutive frames over the whole frame (the masks set its low-speed cut and what the figures average over), which the flow growth rates read.",
    why: "Optical flow is a slow, separate way of measuring growth that the main results do not need, so it runs only when asked." },
  "grof-enabled": { icon: "ic-flow", title: "Enable flow growth rates",
    body: "Off by default. On, growth rates are computed from the flow field: the biomass flux across the chamber opening, normalised by the biomass inside. Needs the flow field to have been run.",
    why: "Flow growth rates are an independent cross-check on the rates measured from tracked cells, so they run only when wanted." },
  // Compute
  "compute-backend": { icon: "ic-layout", title: "Backend",
    body: "How a stage runs its jobs. <strong>Native</strong> (default): one worker per job, so a crash costs one job and an out-of-memory kill is named. Thread, process and serial are for debugging. Thread and serial also run segmentation and tracking on the CPU, much slower. An unrecognised value runs native.",
    why: "Running each job in a process of its own means a crash or a memory failure costs one job, not the whole run; the other modes help when tracing a problem." },
  "compute-max-gpu-jobs": { icon: "ic-grid", title: "Max GPU jobs",
    body: "Most jobs at once on each GPU (default 6, from 1 to 64; a 0 is saved as 6, and a value between 0 and 1 as 1). Free VRAM, cores and RAM can lower the count. Segmentation and tracking can set their own; tracking's is 12 unless set to 0. Choose the cards with <code>CUDA_VISIBLE_DEVICES</code>.",
    why: "Several positions at once on a GPU run faster, until the card runs out of memory; this caps how many." },
  "compute-gpu-mem-per-job": { icon: "ic-threshold", title: "GPU memory per job",
    body: "VRAM budget per position, in MiB, used to size how many GPU jobs fit. <strong>0</strong> (default) = each stage's own estimate. Each worker's VRAM is capped either way.",
    why: "When a stage's own memory estimate is wrong for your data, too many or too few jobs share a card; this replaces the estimate." },
  "compute-gpu-mem-headroom": { icon: "ic-threshold", title: "GPU memory headroom",
    body: "Share of the card's free VRAM held back when sizing (default 0.15): jobs are sized against free × (1 − headroom), and each worker's VRAM cap shrinks by the same share. Raise it if a GPU stage runs out of memory beside another program on the card.",
    why: "Other programs may use the card too; holding some memory back keeps a run from failing when they do." },
  "compute-ram-headroom": { icon: "ic-threshold", title: "RAM headroom fraction",
    body: "Share of the currently free RAM a run may commit (default 0.75). Lower it on a shared machine. <strong>0</strong> commits none, so a RAM-sized stage runs one job at a time; <strong>1</strong> commits all of it above the reserve.",
    why: "On a shared computer a run that takes all the free memory can crash its own or other people's work; this limits its share." },
  "compute-ram-reserve": { icon: "ic-threshold", title: "RAM reserve",
    body: "Host RAM, in GiB, always left free for other users and the system (default 8). Raise it on a shared machine. Sizing still floors at one job.",
    why: "Keeps a fixed amount of memory free for the system and other users, however much is free when the run starts." },
  "compute-max-retries": { icon: "ic-threshold", title: "Max retries",
    body: "How many times a job whose worker died is put back (default 1; 0 = no retry; no upper limit). A retry does not make a job fit in memory: if a stage thrashes, lower the RAM headroom or raise the reserve.",
    why: "A worker can die for a reason that does not recur, and putting its job back once can save it." },
  "compute-retry-backoff": { icon: "ic-interval", title: "Retry backoff",
    body: "Pause, in seconds, before a crashed job is put back (default 5; no upper limit).",
    why: "A short pause lets a passing problem clear before the job runs again." },
  "compute-bio2tiff-max-positions": { icon: "ic-positions", title: "bio2tiff max positions",
    body: "How many positions the export reads at once. <strong>0</strong> (default) = decided from the storage: few over a network share, more from a local disk. Set it when that guess is wrong for your storage.",
    why: "Reading many positions at once speeds export from a fast disk but overloads a network share." },
  "compute-bio2tiff-read-batch": { icon: "ic-frames", title: "bio2tiff read batch",
    body: "Frames per channel read from the raw file in one request (default 8). Larger batches save round trips over a network share and hold more in memory; 1 reads frame by frame.",
    why: "Over a network share every read request has a delay; reading frames in batches makes fewer requests." },
  "compute-max-cpus": { icon: "ic-threshold", title: "Max CPUs",
    body: "Hard ceiling on the CPU cores a run sizes to. <strong>0</strong> (default) = read from the SLURM allocation, the cgroup or the CPU affinity, else the whole machine. Set it when that detection is wrong, or to leave cores to others.",
    why: "Every stage sizes itself to the cores it thinks it has; this corrects a wrong count, or leaves cores for other users." },
  "compute-max-ram": { icon: "ic-threshold", title: "Max RAM",
    body: "Hard ceiling, in GiB, on the host RAM a run sizes to. <strong>0</strong> (default) = read from the SLURM allocation or the cgroup, else the whole machine.",
    why: "Every stage sizes itself to the memory it thinks it has; this corrects a wrong detection, or makes a run use less." },
  "compute-max-gpus": { icon: "ic-threshold", title: "Max GPUs",
    body: "Changes nothing today: <strong>0</strong> (default) is auto, and a higher number is not read as a limit. Every GPU stage uses one card, the first it can see; choose which with <code>CUDA_VISIBLE_DEVICES</code>.",
    why: "It limits nothing today; to choose the cards a run uses, set CUDA_VISIBLE_DEVICES instead." },
  // Notifications
  "notif-telegram-enabled": { icon: "ic-toggle", title: "Enable Telegram",
    body: "Telegram's own switch: it sends only when this is on and Telegram is ticked under Services. Unticking either keeps its settings.",
    why: "Turns Telegram off while keeping its settings, so you can switch it back on later." },
  "notif-telegram-topics": { icon: "ic-toggle", title: "Per-experiment forum topics",
    body: "One forum topic per experiment (on by default). Needs topic mode on for the bot (BotFather) in a private chat, or a supergroup with Topics where the bot has the <em>Manage Topics</em> right. Elsewhere messages go to the chat itself; <code>friendchip notify test</code> says so.",
    why: "Keeps each experiment's messages in a thread of their own, so several runs do not mix in one chat." },
  "notif-telegram-chat-id": { icon: "ic-toggle", title: "Telegram chat ID",
    body: "The chat to post into, stored in the config. Blank (default) = read from the chat ID env var. Find it with <code>friendchip notify discover</code>.",
    why: "Tells the bot where to post; typing it here is simpler than an environment variable when the chat is not secret." },
  "notif-telegram-chat-id-env": { icon: "ic-toggle", title: "Chat ID env var",
    body: "Name of the environment variable holding the chat ID (default <code>FRIENDCHIP_TELEGRAM_CHAT_ID</code>), read when the chat ID above is blank. Only the name is stored.",
    why: "Reads the chat ID from the environment, keeping it out of a config file that may be shared." },
  "notif-telegram-token-env": { icon: "ic-threshold", title: "Bot token env var",
    body: "Name of the environment variable holding the bot token (default <code>FRIENDCHIP_TELEGRAM_TOKEN</code>). There is no key for the token itself, so it never reaches the config.",
    why: "The bot token lets anyone control your bot, so it is read from the environment and never stored." },
  "notif-discord-enabled": { icon: "ic-toggle", title: "Enable Discord",
    body: "Discord's own switch: it sends only when this is on and Discord is ticked under Services. Unticking either keeps its settings.",
    why: "Turns Discord off while keeping its settings, so you can switch it back on later." },
  "notif-discord-threads": { icon: "ic-toggle", title: "Per-experiment forum threads",
    body: "One forum post per experiment (on by default). The webhook must be on a forum or media channel; on a plain text channel every stage posts to the channel itself. FriendChip finds out by trying and remembers the answer per experiment.",
    why: "Keeps each experiment's messages in a thread of their own, so several runs do not mix in one channel." },
  "notif-email-enabled": { icon: "ic-toggle", title: "Enable email",
    body: "Email's own switch: it sends only when this is on and Email is ticked under Services. Unticking either keeps its settings.",
    why: "Turns email off while keeping its settings, so you can switch it back on later." },
  "notif-email-threads": { icon: "ic-toggle", title: "Thread each experiment",
    body: "Thread an experiment's mails together (on by default): one root Message-ID per experiment and recipient list, kept beside the experiment, which every stage mail refers to. Off, each mail stands alone.",
    why: "Keeps an experiment's mails together in your inbox as one conversation." },
  "notif-smtp-starttls": { icon: "ic-toggle", title: "STARTTLS",
    body: "Upgrade the SMTP connection to TLS with STARTTLS (on by default, for port 587). Port 465, which is TLS from the start, and the sendmail transport ignore it. A plain relay on port 25 that does not offer STARTTLS needs it off, or the send fails.",
    why: "Encrypts the connection to the relay so the login and the mail are not sent in the clear; only a relay that cannot encrypt needs it off." },
  // HPC
  "slurm-exp-path": { icon: "ic-source", title: "HPC experiment path",
    body: "The experiment's path as the cluster sees it. Nothing is copied up or back: where the share is mounted on the compute nodes, the run works in place. Blank = derived from the two share roots below; a path typed here always wins.",
    why: "The cluster sees the experiment folder under a different path from your computer, and the jobs must find it there." },
  "slurm-account": { icon: "ic-source", title: "Account",
    body: "The SLURM account the jobs are billed to (<code>--account</code>), not your username. Blank = SLURM's default for you. Override at submission with <code>SLURM_ACCOUNT</code>.",
    why: "Clusters bill jobs to an account, and some refuse a job that names none." },
  "slurm-email": { icon: "ic-source", title: "Email",
    body: "Where SLURM mails about the jobs (<code>--mail-user</code>): array tasks only when one fails, the setup and final jobs at start and end. Blank = no SLURM mail.",
    why: "Lets the cluster tell you when a job fails or the run ends, so you need not watch the queue." },
  "slurm-cpu-partition": { icon: "ic-source", title: "CPU partition",
    body: "Partition for the CPU jobs: setup, denoising and the final analysis job (default <code>cpu</code>). Take the names from your cluster's documentation: a wrong one makes a job pend or be refused at submission. Override with <code>CPU_PARTITION</code>.",
    why: "Clusters group their machines into partitions; jobs that need no GPU belong on CPU machines, where they do not hold up the GPUs." },
  "slurm-gpu-partition": { icon: "ic-source", title: "GPU partition",
    body: "Partition for segmentation, tracking and lineage (default <code>gpu</code>). Override at submission with <code>GPU_PARTITION</code>.",
    why: "The GPU stages must run on machines with a GPU, which clusters group in a partition of their own." },
  "slurm-gres": { icon: "ic-source", title: "GPU resource",
    body: "The <code>--gres</code> request of the three GPU stages, in your cluster's own spelling (default <code>gpu:1</code>; some name the card type, <code>gpu:&lt;type&gt;:1</code>). Override at submission with <code>SEGMENT_GRES</code>, <code>TRACK_GRES</code> or <code>LINEAGE_GRES</code>.",
    why: "Clusters give a GPU only to a job that asks for one, in the cluster's own spelling." },
  "slurm-concurrency": { icon: "ic-grid", title: "Array concurrency",
    body: "How many array tasks run at once (default 2). Override at submission with <code>ARRAY_CONCURRENCY</code>.",
    why: "More tasks at once finish sooner but hold more of the cluster, and queues often limit how many you may run." },
  "slurm-positions-per-task": { icon: "ic-positions", title: "Positions per array task",
    body: "Positions each array task hands to one FriendChip process, which may run them at once on the card (default 1). Raise it when the queue limits how many GPUs you may hold; each stage's time limit scales with it. Override at submission with <code>POSITIONS_PER_TASK</code>.",
    why: "Some queues limit how many GPU jobs you may hold; giving each task several positions gets the work done within that limit." },
  "slurm-cuda": { icon: "ic-source", title: "CUDA module",
    body: "An environment module the GPU jobs (segmentation, tracking, lineage) load first; the other jobs skip it. Usually blank: the pixi environments ship their own CUDA. Override at submission with <code>CUDA_MODULE</code>.",
    why: "Some clusters need a module loaded before a GPU can be used, although FriendChip's environments usually bring what they need." },
};

let popEl = null;
let activeTrigger = null;
let hoverTimer = null;
// A PINNED popover was opened by a click and stays until it is dismissed the
// same way (or by Escape, or by a click elsewhere). Hover and focus open the
// same element as a transient tooltip, and only a transient one is closed by
// the 140 ms leave timer. One `activeTrigger` served both, so the ordinary
// pointer sequence hover -> click hit `onTriggerActivate` with the trigger
// ALREADY active and closed it, and a later click that did open it was
// dismissed by the next mouseout — there was no way to keep the advertised
// click-to-pin open long enough to read a long entry.
let pinned = false;
let popId = 0;

// Hover/focus open the popover as a tooltip; a short close delay lets the pointer
// travel from the icon into the popover (and between adjacent icons) without flicker.
function cancelClose() {
  if (hoverTimer) { clearTimeout(hoverTimer); hoverTimer = null; }
}
function scheduleClose() {
  if (pinned) return;          // a pinned popover is dismissed explicitly
  cancelClose();
  hoverTimer = setTimeout(closePopover, 140);
}
function hoverOpen(trigger) {
  cancelClose();
  if (pinned && activeTrigger !== trigger) return;  // don't steal a pinned one
  if (activeTrigger !== trigger) {
    closePopover();
    openPopover(trigger);
  }
}

function buildPopover() {
  const el = document.createElement("div");
  el.className = "param-pop";
  // A TOOLTIP, not a dialog: it takes no focus and traps none. It was `role="dialog"`
  // appended to the end of <body> with no id and no relationship to its trigger, so a
  // keyboard user saw it appear and their screen reader was told only `aria-expanded` —
  // the explanation itself was never announced. `aria-describedby` on the
  // trigger is what names it.
  el.setAttribute("role", "tooltip");
  el.id = `param-pop-${++popId}`;
  el.hidden = true;
  el.innerHTML =
    '<div class="param-pop-fig"><svg viewBox="0 0 24 24" aria-hidden="true"><use></use></svg></div>' +
    '<div class="param-pop-title"></div>' +
    '<p class="param-pop-body"></p>' +
    '<p class="param-pop-why"><span class="param-pop-why-lead">Why it is here: </span>' +
    '<span class="param-pop-why-text"></span></p>';
  document.body.appendChild(el);
  // Clicks inside the popover should not close it via the document handler.
  el.addEventListener("click", (e) => e.stopPropagation());
  // Keep the popover open while the pointer is over it (tooltip hover path).
  el.addEventListener("mouseenter", cancelClose);
  el.addEventListener("mouseleave", scheduleClose);
  return el;
}

function closePopover() {
  pinned = false;
  if (!popEl || popEl.hidden) return;
  popEl.hidden = true;
  if (activeTrigger) {
    activeTrigger.setAttribute("aria-expanded", "false");
    activeTrigger.removeAttribute("aria-describedby");
    activeTrigger = null;
  }
}

function positionPopover(trigger) {
  const margin = 8;
  const r = trigger.getBoundingClientRect();
  const pw = popEl.offsetWidth;
  const ph = popEl.offsetHeight;
  const sx = window.scrollX;
  const sy = window.scrollY;

  // Prefer below-right of the icon; flip up if it would overflow the viewport bottom.
  let top = r.bottom + sy + 6;
  let origin = "top left";
  if (r.bottom + 6 + ph > window.innerHeight && r.top - 6 - ph > 0) {
    top = r.top + sy - ph - 6;
    origin = "bottom left";
  }
  // The open transition scales from the corner touching the trigger (app.css).
  popEl.style.setProperty("--pop-origin", origin);
  let left = r.left + sx;
  const maxLeft = sx + window.innerWidth - pw - margin;
  if (left > maxLeft) left = Math.max(sx + margin, maxLeft);

  popEl.style.top = `${Math.round(top)}px`;
  popEl.style.left = `${Math.round(left)}px`;
}

function openPopover(trigger) {
  const key = trigger.getAttribute("data-param-help");
  const entry = PARAM_HELP[key];
  if (!entry) return;
  if (!popEl) popEl = buildPopover();

  popEl.querySelector("use").setAttribute("href", `${SPRITE}#${entry.icon}`);
  popEl.querySelector(".param-pop-title").textContent = entry.title;
  popEl.querySelector(".param-pop-body").innerHTML = entry.body;
  // Plain text: set as text, never parsed as HTML.
  popEl.querySelector(".param-pop-why-text").textContent = entry.why || "";
  popEl.querySelector(".param-pop-why").hidden = !entry.why;

  popEl.hidden = false;
  positionPopover(trigger);
  trigger.setAttribute("aria-expanded", "true");
  // The programmatic trigger -> content relationship. Without it the help text
  // is visible and unreachable: a screen reader is told the button is expanded
  // and nothing about what it expanded to.
  trigger.setAttribute("aria-describedby", popEl.id);
  activeTrigger = trigger;
}

function onTriggerActivate(trigger) {
  // A click PINS. Only a click on the already-PINNED trigger closes it — the
  // test used to be "is this trigger active", which the preceding hover or
  // focus had already made true, so the ordinary pointer sequence closed the
  // popover instead of pinning it.
  if (pinned && activeTrigger === trigger && popEl && !popEl.hidden) {
    closePopover();
    return;
  }
  if (activeTrigger !== trigger || !popEl || popEl.hidden) {
    closePopover();
    openPopover(trigger);
  }
  cancelClose();
  pinned = true;
}

export function initParamHelp() {
  // Delegated click — works for controls in collapsed accordions and tabs alike.
  document.addEventListener("click", (e) => {
    const trigger = e.target.closest(".param-icon[data-param-help]");
    if (trigger) {
      // Also keeps the help button a SEPARATE control from the field: it sits
      // inside a `<label for="...">`, and without this a click on it would
      // activate that label and move focus into the input.
      e.preventDefault();
      onTriggerActivate(trigger);
      return;
    }
    closePopover(); // click anywhere else dismisses
  });

  // Hover + keyboard-focus open the popover as a tooltip (click still pins/toggles).
  document.addEventListener("mouseover", (e) => {
    const trigger = e.target.closest(".param-icon[data-param-help]");
    if (trigger) hoverOpen(trigger);
  });
  document.addEventListener("mouseout", (e) => {
    const trigger = e.target.closest(".param-icon[data-param-help]");
    if (trigger && !trigger.contains(e.relatedTarget)) scheduleClose();
  });
  document.addEventListener("focusin", (e) => {
    const trigger = e.target.closest && e.target.closest(".param-icon[data-param-help]");
    if (trigger) hoverOpen(trigger);
  });
  document.addEventListener("focusout", (e) => {
    const trigger = e.target.closest && e.target.closest(".param-icon[data-param-help]");
    if (trigger) scheduleClose();
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      const wasOpen = popEl && !popEl.hidden;
      const focusBack = activeTrigger;
      closePopover();
      if (wasOpen && focusBack) focusBack.focus();
    }
  });

  // Reposition / dismiss on layout changes so the popover never floats orphaned.
  window.addEventListener("scroll", closePopover, true);
  window.addEventListener("resize", closePopover);
}

initParamHelp();
