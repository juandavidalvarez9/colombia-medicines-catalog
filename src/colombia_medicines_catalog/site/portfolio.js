// Portfolio style 1.0: the behavior of the shared controls. The source is
// juandavidalvarez9.github.io/static; each repository carries its own copy.

// A button that opens the panel next to it. Escape closes it and gives the
// focus back to the button; a click or the focus going elsewhere closes it.
// `onOpen` runs before the panel shows, to fill it.
export function dropdown(root, onOpen = () => {}) {
  const button = root.querySelector("button[aria-expanded]");
  const panel = root.querySelector(".panel");

  function close() {
    panel.hidden = true;
    button.setAttribute("aria-expanded", "false");
  }

  function open() {
    onOpen(panel);
    panel.hidden = false;
    button.setAttribute("aria-expanded", "true");
    // Keep the panel inside the screen.
    panel.style.left = "0";
    const over = panel.getBoundingClientRect().right + 16 -
      document.documentElement.clientWidth;
    if (over > 0) {
      panel.style.left = `${-over}px`;
    }
  }

  button.addEventListener("click", () => (panel.hidden ? open() : close()));
  root.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !panel.hidden) {
      event.preventDefault();
      close();
      button.focus();
    }
  });
  root.addEventListener("focusout", (event) => {
    if (event.relatedTarget && !root.contains(event.relatedTarget)) {
      close();
    }
  });
  document.addEventListener("pointerdown", (event) => {
    if (!root.contains(event.target)) {
      close();
    }
  });
  return { open, close };
}

let voice = null;

// Says a short text to a screen reader, without showing it.
export function say(text) {
  if (!voice) {
    voice = document.createElement("p");
    voice.className = "sr-only";
    voice.setAttribute("role", "status");
    document.body.append(voice);
  }
  voice.textContent = text;
}

// Copies a text and tells it on the button for a moment.
export async function copy(button, text) {
  const label = button.dataset.label ?? button.textContent;
  button.dataset.label = label;
  let told = "Copied";
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    told = "Could not copy";
  }
  button.textContent = told;
  say(told);
  clearTimeout(button.timer);
  button.timer = setTimeout(() => {
    button.textContent = label;
  }, 1500);
}
