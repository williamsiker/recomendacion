const appEl = document.querySelector(".app");
const API_BASE =
  (appEl && appEl.dataset.apiBase) || `${window.location.protocol}//${window.location.host}`;

const movieSelect = document.querySelector("#movieSelect");
const movieSearch = document.querySelector("#movieSearch");
const suggestionsList = document.querySelector("#suggestionsList");
const searchButton = document.querySelector("#searchButton");
const topNInput = document.querySelector("#topN");
const resultsContainer = document.querySelector("#results");
const statusMessage = document.querySelector("#statusMessage");
const clearButton = document.querySelector("#clearButton");
const form = document.querySelector("#searchForm");
const cardTemplate = document.querySelector("#cardTemplate");

const selectedMovieSection = document.querySelector("#selectedMovie");
const selectedPoster = document.querySelector("#selectedPoster");
const selectedPosterPlaceholder = document.querySelector("#selectedPosterPlaceholder");
const selectedTitle = document.querySelector("#selectedTitle");
const selectedMeta = document.querySelector("#selectedMeta");
const selectedGenres = document.querySelector("#selectedGenres");
const selectedOverview = document.querySelector("#selectedOverview");
const selectedDirector = document.querySelector("#selectedDirector");
const selectedCastLabel = document.querySelector("#selectedCastLabel");
const selectedCast = document.querySelector("#selectedCast");
const selectedKeywordsLabel = document.querySelector("#selectedKeywordsLabel");
const selectedKeywords = document.querySelector("#selectedKeywords");

let catalog = [];
const catalogById = new Map();
const catalogByTitle = new Map();
const movieDetailsCache = new Map();
let currentSuggestions = [];
let suggestionsHideTimeout;

async function fetchJSON(endpoint, params = {}) {
  const url = new URL(endpoint, API_BASE);
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") {
      url.searchParams.set(key, value);
    }
  });

  const response = await fetch(url.toString(), {
    headers: { Accept: "application/json" },
  });

  if (!response.ok) {
    let detail = "";
    try {
      const data = await response.json();
      detail = data.detail || data.message || "";
    } catch {
      detail = "";
    }
    throw new Error(detail || `Error ${response.status}`);
  }

  return response.json();
}

async function loadCatalog() {
  setStatus("Cargando catálogo...");
  try {
    const data = await fetchJSON("/movies", { limit: 5000 });
    catalog = (data.results || []).map((item) => ({
      movie_id: Number(item.movie_id),
      title: item.title,
      release_year: item.release_year,
      genres: item.genres || [],
      vote_average: item.vote_average,
    }));
    catalog.sort((a, b) => a.title.localeCompare(b.title, "es", { sensitivity: "base" }));
    updateCatalogMaps(catalog);
    fillMovieSelect(catalog.slice(0, 100));
    renderSuggestions([]);
    setStatus(`Catálogo cargado (${catalog.length} títulos disponibles).`, "success");
  } catch (error) {
    console.error(error);
    setStatus("No se pudo cargar el catálogo inicial.", "error");
  }
}

function updateCatalogMaps(items) {
  catalogById.clear();
  catalogByTitle.clear();
  items.forEach((item) => {
    catalogById.set(item.movie_id, item);
    catalogByTitle.set(item.title.toLowerCase(), item);
  });
}

function filterCatalog(query) {
  const normalized = query.trim().toLowerCase();
  if (!normalized) {
    return [...catalog];
  }

  return catalog.filter((entry) => {
    const titleMatch = entry.title.toLowerCase().includes(normalized);
    const genreMatch = (entry.genres || []).some((genre) => genre.toLowerCase().includes(normalized));
    return titleMatch || genreMatch;
  });
}

function fillMovieSelect(items) {
  movieSelect.innerHTML = "";
  if (!items.length) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "Sin resultados";
    movieSelect.append(option);
    movieSelect.disabled = true;
    return;
  }

  movieSelect.disabled = false;

  const limited = items.slice(0, 120);
  limited.forEach((movie) => {
    const option = document.createElement("option");
    option.value = String(movie.movie_id);
    option.dataset.title = movie.title;
    option.textContent = movie.release_year
      ? `${movie.title} (${movie.release_year})`
      : movie.title;
    movieSelect.append(option);
  });
}

function renderSuggestions(items) {
  suggestionsList.innerHTML = "";
  currentSuggestions = items;

  if (!items.length) {
    suggestionsList.hidden = true;
    return;
  }

  const fragment = document.createDocumentFragment();
  items.slice(0, 12).forEach((movie) => {
    const li = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "suggestion-item";
    button.dataset.movieId = String(movie.movie_id);

    const titleSpan = document.createElement("span");
    titleSpan.textContent = movie.title;

    const metaSpan = document.createElement("span");
    metaSpan.className = "suggestion-meta";
    const metaParts = [];
    if (movie.release_year) {
      metaParts.push(movie.release_year);
    }
    if (movie.genres && movie.genres.length) {
      metaParts.push(movie.genres[0]);
    }
    metaSpan.textContent = metaParts.join(" • ");

    button.append(titleSpan, metaSpan);
    li.append(button);
    fragment.append(li);
  });

  suggestionsList.append(fragment);
  suggestionsList.hidden = false;
}

function hideSuggestions(immediate = false) {
  if (immediate) {
    suggestionsList.hidden = true;
    return;
  }
  clearTimeout(suggestionsHideTimeout);
  suggestionsHideTimeout = setTimeout(() => {
    suggestionsList.hidden = true;
  }, 150);
}

function setStatus(message, type = "info") {
  statusMessage.textContent = message;
  statusMessage.dataset.type = type;
}

function selectMovieById(movieId, { updateInput = true } = {}) {
  const movie = catalogById.get(Number(movieId));
  if (!movie) {
    return null;
  }
  movieSelect.value = String(movie.movie_id);
  if (updateInput) {
    movieSearch.value = movie.title;
  }
  return movie;
}

function getMovieFromSelection() {
  const selectedId = movieSelect.value ? Number(movieSelect.value) : null;
  if (selectedId && catalogById.has(selectedId)) {
    return catalogById.get(selectedId);
  }

  const typed = movieSearch.value.trim().toLowerCase();
  if (typed && catalogByTitle.has(typed)) {
    return catalogByTitle.get(typed);
  }

  return null;
}

function handleSearchInput() {
  const query = movieSearch.value;
  const matches = filterCatalog(query);
  renderSuggestions(matches);
  fillMovieSelect(matches);
  if (!matches.length && query.trim()) {
    setStatus(`No se encontraron coincidencias para "${query.trim()}".`, "info");
  } else if (query.trim()) {
    setStatus(`Coincidencias para "${query.trim()}": ${matches.length}.`, "success");
  }
}

function handleSearchAction() {
  const query = movieSearch.value.trim();
  if (!query) {
    setStatus("Ingresa un término para buscar en el catálogo.");
    renderSuggestions([]);
    fillMovieSelect(catalog.slice(0, 100));
    return;
  }

  const matches = filterCatalog(query);
  if (!matches.length) {
    setStatus(`No se encontraron coincidencias para "${query}".`, "info");
    renderSuggestions([]);
    fillMovieSelect([]);
    return;
  }

  renderSuggestions(matches);
  fillMovieSelect(matches);
  const movie = selectMovieById(matches[0].movie_id, { updateInput: true });
  if (movie) {
    ensureMovieDetail(movie).then((detail) => {
      if (detail) {
        renderSelectedMovie(detail);
      }
    });
  }

  setStatus(`Encontrados ${matches.length} títulos que coinciden con "${query}".`, "success");
}

function handleSuggestionClick(event) {
  const button = event.target.closest(".suggestion-item");
  if (!button) {
    return;
  }
  const movieId = Number(button.dataset.movieId);
  const movie = selectMovieById(movieId, { updateInput: true });
  hideSuggestions(true);
  if (movie) {
    ensureMovieDetail(movie).then((detail) => {
      if (detail) {
        renderSelectedMovie(detail);
      }
    });
  }
}

function handleMovieSelectChange() {
  const movieId = Number(movieSelect.value);
  if (!movieId) {
    return;
  }
  const movie = selectMovieById(movieId, { updateInput: true });
  if (movie) {
    ensureMovieDetail(movie).then((detail) => {
      if (detail) {
        renderSelectedMovie(detail);
      }
    });
  }
}

async function ensureMovieDetail(movie) {
  if (!movie) {
    return null;
  }
  if (movieDetailsCache.has(movie.movie_id)) {
    return movieDetailsCache.get(movie.movie_id);
  }
  try {
    const detail = await fetchJSON("/movies/details", { movie_id: movie.movie_id });
    movieDetailsCache.set(movie.movie_id, detail);
    return detail;
  } catch (error) {
    console.warn(`No se pudo obtener detalles para ${movie.title}:`, error);
    return null;
  }
}

async function requestRecommendations(movie, topN) {
  setStatus(`Calculando recomendaciones para "${movie.title}"...`);
  try {
    const data = await fetchJSON("/recommendations", {
      title: movie.title,
      top_n: topN,
    });

    if (data.base) {
      movieDetailsCache.set(data.base.movie_id, data.base);
      renderSelectedMovie(data.base);
    } else {
      const detail = await ensureMovieDetail(movie);
      if (detail) {
        renderSelectedMovie(detail);
      } else {
        renderSelectedMovie({ title: movie.title });
      }
    }

    (data.results || []).forEach((result) => {
      if (result && typeof result.movie_id !== "undefined") {
        movieDetailsCache.set(result.movie_id, result);
      }
    });

    renderResults(movie.title, data.results || []);

    if (data.count) {
      setStatus(`Mostrando ${data.count} recomendaciones para "${movie.title}".`, "success");
    } else {
      setStatus(`No se encontraron recomendaciones para "${movie.title}".`, "info");
    }
  } catch (error) {
    console.error(error);
    renderResults(movie.title, []);
    setStatus(error.message || "Error al obtener recomendaciones.", "error");
  }
}

function setPosterAssets(imgEl, placeholderEl, url, title) {
  if (!imgEl || !placeholderEl) {
    return;
  }
  if (url) {
    imgEl.src = url;
    imgEl.alt = `Póster de ${title}`;
    imgEl.hidden = false;
    placeholderEl.hidden = true;
  } else {
    imgEl.src = "";
    imgEl.alt = `Póster no disponible para ${title}`;
    imgEl.hidden = true;
    placeholderEl.hidden = false;
  }
}

function renderSelectedMovie(detail) {
  if (!detail) {
    selectedMovieSection.hidden = true;
    return;
  }

  selectedMovieSection.hidden = false;
  selectedTitle.textContent = detail.title || "Película seleccionada";

  const metaParts = [];
  if (detail.release_year) {
    metaParts.push(detail.release_year);
  }
  if (detail.runtime) {
    metaParts.push(`${detail.runtime} min`);
  }
  if (detail.vote_average) {
    const rating = Number(detail.vote_average).toFixed(1);
    if (detail.vote_count) {
      metaParts.push(`⭐ ${rating} (${Number(detail.vote_count).toLocaleString()} votos)`);
    } else {
      metaParts.push(`⭐ ${rating}`);
    }
  }
  selectedMeta.textContent = metaParts.join(" • ");
  selectedMeta.hidden = metaParts.length === 0;

  const overviewText =
    detail.overview && detail.overview.trim()
      ? detail.overview.trim()
      : "Sinopsis no disponible para esta película.";
  selectedOverview.textContent = overviewText;
  selectedOverview.hidden = !overviewText;

  renderChips(selectedGenres, detail.genres, { limit: 6 });
  renderChips(selectedCast, detail.cast, { limit: 6, labelElement: selectedCastLabel });
  renderChips(selectedKeywords, detail.keywords, {
    limit: 10,
    labelElement: selectedKeywordsLabel,
  });

  if (detail.director) {
    selectedDirector.textContent = `Dirección: ${detail.director}`;
    selectedDirector.hidden = false;
  } else {
    selectedDirector.hidden = true;
  }

  setPosterAssets(selectedPoster, selectedPosterPlaceholder, detail.poster_url, detail.title);
}

function renderResults(baseTitle, results) {
  resultsContainer.innerHTML = "";
  if (!results.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = `Sin resultados para "${baseTitle}".`;
    resultsContainer.append(empty);
    return;
  }

  const fragment = document.createDocumentFragment();
  results.forEach((item) => {
    const card = cardTemplate.content.cloneNode(true);
    const poster = card.querySelector(".poster");
    const placeholder = card.querySelector(".poster-placeholder");
    const score = card.querySelector(".score");
    const title = card.querySelector(".title");
    const subtitle = card.querySelector(".subtitle");
    const metaList = card.querySelector(".meta-list");
    const genresGroup = card.querySelector(".chip-group.genres");
    const overview = card.querySelector(".overview");
    const keywordsGroup = card.querySelector(".chip-group.keywords");
    const castGroup = card.querySelector(".chip-group.cast");

    setPosterAssets(poster, placeholder, item.poster_url, item.title);

    if (typeof item.score === "number") {
      score.textContent = `${Math.round(item.score * 100)}%`;
    } else {
      score.textContent = "—";
    }

    title.textContent = item.title;
    subtitle.textContent = item.release_year ? `Estreno: ${item.release_year}` : "";
    subtitle.hidden = !item.release_year;

    renderMetaList(metaList, item);
    renderChips(genresGroup, item.genres, { limit: 4 });

    if (item.overview && item.overview.trim()) {
      overview.textContent = item.overview.trim();
      overview.hidden = false;
    } else {
      overview.hidden = true;
    }

    renderChips(keywordsGroup, item.keywords, { limit: 6 });
    renderChips(castGroup, item.cast, { limit: 4 });

    fragment.append(card);
  });

  resultsContainer.append(fragment);
}

function renderMetaList(element, detail) {
  if (!element) return;
  element.innerHTML = "";
  const items = [];

  if (detail.vote_average) {
    items.push(`⭐ ${Number(detail.vote_average).toFixed(1)}`);
  }
  if (detail.runtime) {
    items.push(`${detail.runtime} min`);
  }
  if (detail.director) {
    items.push(`Dir. ${detail.director}`);
  }

  if (items.length === 0) {
    element.hidden = true;
    return;
  }

  items.forEach((text) => {
    const li = document.createElement("li");
    li.textContent = text;
    element.append(li);
  });
  element.hidden = false;
}

function renderChips(container, values, options = {}) {
  if (!container) return;
  container.innerHTML = "";
  const labelElement = options.labelElement;

  let entries = Array.isArray(values) ? values.filter(Boolean) : [];
  if (typeof options.limit === "number") {
    entries = entries.slice(0, options.limit);
  }

  if (!entries.length) {
    container.hidden = true;
    if (labelElement) {
      labelElement.hidden = true;
    }
    return;
  }

  const fragment = document.createDocumentFragment();
  entries.forEach((value) => {
    const chip = document.createElement("span");
    chip.className = "chip";
    chip.textContent = value;
    fragment.append(chip);
  });

  container.append(fragment);
  container.hidden = false;
  if (labelElement) {
    labelElement.hidden = false;
  }
}

function clearInterface() {
  movieSearch.value = "";
  topNInput.value = "5";
  renderSuggestions([]);
  fillMovieSelect(catalog.slice(0, 100));
  resultsContainer.innerHTML = "";
  selectedMovieSection.hidden = true;
  setStatus("Formulario reiniciado.");
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const movie = getMovieFromSelection();
  if (!movie) {
    setStatus("Selecciona una película válida antes de solicitar recomendaciones.", "error");
    return;
  }

  const topN = Math.min(Math.max(Number.parseInt(topNInput.value, 10) || 5, 1), 20);
  requestRecommendations(movie, topN);
});

searchButton.addEventListener("click", () => {
  handleSearchAction();
});

movieSearch.addEventListener("input", () => {
  handleSearchInput();
});

movieSearch.addEventListener("focus", () => {
  if (currentSuggestions.length) {
    suggestionsList.hidden = false;
  }
});

movieSearch.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    handleSearchAction();
  }
});

movieSearch.addEventListener("blur", () => {
  hideSuggestions();
});

suggestionsList.addEventListener("mousedown", (event) => {
  // Prevenir que el blur del input oculte la lista antes de procesar el click.
  event.preventDefault();
});

suggestionsList.addEventListener("click", handleSuggestionClick);
movieSelect.addEventListener("change", handleMovieSelectChange);

clearButton.addEventListener("click", () => {
  clearInterface();
});

document.addEventListener("DOMContentLoaded", () => {
  loadCatalog();
});
