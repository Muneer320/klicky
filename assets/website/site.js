// Progressive enhancement only. No analytics or storage; keyboard handling stays on tabs.
const platform = navigator.userAgentData?.platform || navigator.platform;
const unsupportedOS =
  /Android|iPhone|iPad|iPod|CrOS/i.test(navigator.userAgent) ||
  (/Mac/i.test(platform) && navigator.maxTouchPoints > 1);
const detectedOS = unsupportedOS
  ? null
  : /Win/i.test(platform)
    ? "windows"
    : /Mac/i.test(platform)
      ? "macos"
      : /Linux/i.test(platform)
        ? "linux"
        : null;

const osHint = document.getElementById("os-hint");
const tabSelectors = new Map();
for (const group of document.querySelectorAll("[data-tabs]")) {
  const panels = [...group.children].filter((child) => child.dataset.tabLabel);
  if (!panels.length) {
    continue;
  }
  const list = document.createElement("div");
  list.className = "install-tabs";
  list.setAttribute("role", "tablist");
  list.setAttribute("aria-label", group.dataset.tabs);
  const buttons = panels.map((panel) => {
    const button = document.createElement("button");
    button.type = "button";
    button.id = `${panel.id}-tab`;
    button.textContent = panel.dataset.tabLabel;
    button.setAttribute("role", "tab");
    button.setAttribute("aria-controls", panel.id);
    panel.setAttribute("role", "tabpanel");
    panel.setAttribute("aria-labelledby", button.id);
    panel.tabIndex = 0;
    list.append(button);
    return button;
  });
  const select = (index) => {
    panels.forEach((panel, i) => {
      panel.hidden = i !== index;
      buttons[i].setAttribute("aria-selected", String(i === index));
      buttons[i].tabIndex = i === index ? 0 : -1;
    });
    if (group.id === "install-platforms" && osHint) {
      osHint.textContent = `${panels[index].dataset.tabLabel} selected. You can choose another system or installation method.`;
    }
  };
  panels.forEach((panel, index) => {
    tabSelectors.set(panel, () => select(index));
  });
  buttons.forEach((button, index) => {
    button.addEventListener("click", () => select(index));
    button.addEventListener("keydown", (event) => {
      let next;
      if (event.key === "ArrowRight") {
        next = (index + 1) % buttons.length;
      } else if (event.key === "ArrowLeft") {
        next = (index - 1 + buttons.length) % buttons.length;
      } else if (event.key === "Home") {
        next = 0;
      } else if (event.key === "End") {
        next = buttons.length - 1;
      } else {
        return;
      }
      event.preventDefault();
      select(next);
      buttons[next].focus();
    });
  });
  group.prepend(list);
  group.classList.add("tabs-ready");
  const initial =
    group.id === "install-platforms" && detectedOS
      ? panels.findIndex((panel) => panel.id === `os-${detectedOS}`)
      : 0;
  select(Math.max(0, initial));
}

// Reveal tab panels and pack disclosures before scrolling to a fragment.
const revealFragment = () => {
  let id = location.hash.slice(1);
  try {
    id = decodeURIComponent(id);
  } catch {
    return;
  }
  const target = id && document.getElementById(id);
  let found = false;
  for (let node = target; node; node = node.parentElement) {
    const select = tabSelectors.get(node);
    if (select) {
      select();
      found = true;
    }
    if (node.matches("details.pack[hidden]")) {
      clearSoundFilters?.();
    }
    if (node.matches("details.pack") && !node.open) {
      node.open = true;
      found = true;
    }
  }
  if (found) {
    target.scrollIntoView();
  }
};
let clearSoundFilters;

const copyStatus = document.getElementById("copy-status");
let announcementTimer;
let latestCopy = 0;

const announceCopy = (message, request) => {
  if (!copyStatus || request !== latestCopy) {
    return;
  }
  window.clearTimeout(announcementTimer);
  copyStatus.textContent = "";
  // Give repeated messages a distinct live-region update.
  announcementTimer = window.setTimeout(() => {
    if (request === latestCopy) {
      copyStatus.textContent = message;
    }
  }, 60);
};

for (const button of document.querySelectorAll("[data-copy]")) {
  button.hidden = false;
  let labelTimer;
  const command = button.getAttribute("aria-label")?.replace(/^Copy\s+/i, "") || "Command";
  const copyCommand = async (request) => {
    const code = document.getElementById(button.dataset.copy);
    if (!code) {
      return;
    }
    try {
      await navigator.clipboard.writeText(code.textContent.trim());
      if (request !== latestCopy) {
        return;
      }
      button.textContent = "Copied";
      announceCopy(`${command} copied.`, request);
    } catch {
      if (request !== latestCopy) {
        return;
      }
      const selection = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(code);
      selection.removeAllRanges();
      selection.addRange(range);
      button.textContent = "Select & copy";
      announceCopy(`${command} selected. Use your browser's Copy command.`, request);
    }
    window.clearTimeout(labelTimer);
    labelTimer = window.setTimeout(() => {
      button.textContent = "Copy";
    }, 2200);
  };
  button.addEventListener("click", () => {
    const request = ++latestCopy;
    copyCommand(request).catch(() => {
      announceCopy("Copy unavailable. Select the command manually.", request);
    });
  });
}
for (const link of document.querySelectorAll(".preview-link")) {
  let feedbackTimer;
  const copyPreviewLink = async (request) => {
    const url = link.href;
    let copied = false;
    try {
      await navigator.clipboard.writeText(url);
      copied = true;
    } catch {
      // Leave a shareable URL in the address bar if clipboard access is denied.
    }
    if (request !== latestCopy) {
      return;
    }
    if (copied) {
      link.classList.add("copied");
      window.clearTimeout(feedbackTimer);
      feedbackTimer = window.setTimeout(() => link.classList.remove("copied"), 2200);
      announceCopy("Preview link copied.", request);
    } else {
      if (location.href !== url) {
        history.pushState(null, "", url);
      }
      link.classList.remove("copied");
      announceCopy("Copy the preview link from the address bar.", request);
    }
  };
  link.addEventListener("click", (event) => {
    if (event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) {
      return;
    }
    event.preventDefault();
    const request = ++latestCopy;
    copyPreviewLink(request).catch(() => {
      announceCopy("Copy unavailable. Use the preview link's context menu.", request);
    });
  });
}

const previews = [...document.querySelectorAll("audio")];
const players = [...document.querySelectorAll("audio, video")];
const soundRoom = document.getElementById("sounds");
const reflectPlayback = () =>
  soundRoom?.classList.toggle(
    "is-playing",
    previews.some((audio) => !audio.paused && !audio.ended),
  );
for (const player of players) {
  player.addEventListener("play", () => {
    for (const other of players) {
      if (other !== player) {
        other.pause();
      }
    }
    reflectPlayback();
  });
  player.addEventListener("pause", reflectPlayback);
  player.addEventListener("ended", reflectPlayback);
}

const soundFilters = document.querySelector(".sound-filters");
if (soundRoom && soundFilters) {
  const packSearch = soundFilters.querySelector("#sound-pack-search");
  const switchType = soundFilters.querySelector("#sound-switch-type");
  const resultCount = soundRoom.querySelector("#sound-results");
  const emptyState = soundRoom.querySelector("#sound-empty");
  const packs = [...soundRoom.querySelectorAll(".sound-grid > .pack")];

  const updateSoundFilters = () => {
    const query = packSearch.value.trim().toLowerCase();
    const type = switchType.value;
    let visible = 0;

    for (const pack of packs) {
      const nameMatches = pack.dataset.packName.includes(query);
      const typeMatches = type === "all" || pack.dataset.switchType === type;
      const matches = nameMatches && typeMatches;

      if (!matches) {
        for (const audio of pack.querySelectorAll("audio")) {
          if (!audio.paused && !audio.ended) {
            audio.pause();
          }
        }
        pack.open = false;
      }
      pack.hidden = !matches;
      visible += Number(matches);
    }

    resultCount.textContent = `Showing ${visible} of ${packs.length} packs`;
    emptyState.hidden = visible !== 0;
    reflectPlayback();
  };

  clearSoundFilters = () => {
    packSearch.value = "";
    switchType.value = "all";
    updateSoundFilters();
  };
  packSearch.addEventListener("input", updateSoundFilters);
  switchType.addEventListener("change", updateSoundFilters);
  soundFilters.hidden = false;
  updateSoundFilters();
}

revealFragment();
window.addEventListener("hashchange", revealFragment);

const contributorWindow = document.querySelector(".contributor-window");
if (contributorWindow && "ResizeObserver" in window && CSS.supports("selector(:has(a:focus-visible))")) {
  const track = contributorWindow.querySelector(".contributor-track");
  const portraits = track.querySelector(".contributor-faces");
  const repeat = portraits.cloneNode(true);
  repeat.setAttribute("aria-hidden", "true");
  for (const link of repeat.querySelectorAll("a")) {
    link.tabIndex = -1;
  }
  track.append(repeat);
  const resizePortraits = () => {
    const overflow = portraits.scrollWidth > contributorWindow.clientWidth;
    contributorWindow.classList.toggle("is-overflowing", overflow);
  };
  new ResizeObserver(resizePortraits).observe(contributorWindow);
}
