// ESLint flat config — the v9+ replacement for `.eslintrc.json`.
//
// `eslint-config-next` from v16 onwards ships as a first-class flat
// config array exported from `eslint-config-next/core-web-vitals`,
// so we import it directly. The `FlatCompat` bridge used during the
// 15.x → 16 transition is no longer needed (and chokes on the v16
// preset, which now reaches its plugins through a circular ref the
// legacy validator can't `JSON.stringify`).
import nextCoreWebVitals from "eslint-config-next/core-web-vitals";

// A removal draws one of two icons, both from `ACTION_ICONS` in components/ui/Button.tsx: `remove`
// (a cross, minor, acts at once) or `delete` (a trash, important, behind <ConfirmButton>). Any
// other file that imports a cross, a trash or a look-alike from lucide-react fails the lint.
const REMOVAL_ICONS = [
  "Ban",
  "CircleMinus",
  "CircleSlash",
  "CircleSlash2",
  "CircleX",
  "Eraser",
  "MinusCircle",
  "SquareX",
  "Trash",
  "Trash2",
  "UserX",
  "X",
  "XCircle",
  "XSquare",
];

// Primitives that left the codebase for the one primitive of their job (docs/design.md,
// Primitives by job): a module under one of these names comes back only through that table.
const RETIRED_PRIMITIVES = {
  "@/components/ui/AccountPicker": "Search an account with <ItemSearch>.",
  "@/components/ui/OptionPicker": "Pick from a vocabulary with <OptionSearch>.",
  "@/components/ui/ChipBucket": "Pick from a vocabulary with <OptionSearch>.",
  "@/components/ui/Disclosure": "Collapse a section with the <SectionEyebrow> toggle.",
};

const retiredPrimitivePaths = Object.entries(RETIRED_PRIMITIVES).map(([name, message]) => ({
  name,
  message,
}));

const removalIconPaths = (names, message) =>
  names.length > 0
    ? [
        {
          name: "lucide-react",
          importNames: names.flatMap((n) => [n, `${n}Icon`, `Lucide${n}`]),
          message,
        },
      ]
    : [];

const restrictImports = ({ removalNames = REMOVAL_ICONS, paths = [], patterns = [] } = {}) => ({
  "no-restricted-imports": [
    "error",
    {
      paths: [
        ...removalIconPaths(removalNames, REMOVAL_MESSAGE),
        ...retiredPrimitivePaths,
        ...paths,
      ],
      ...(patterns.length > 0 ? { patterns } : {}),
    },
  ],
});

const X_ALLOWED_REMOVAL_ICONS = REMOVAL_ICONS.filter((n) => n !== "X");

const UPWARD_COMPONENT_PATTERNS = [
  {
    group: [
      "@/components/*",
      "@/components/**",
      "../components/*",
      "../components/**",
      "../../components/*",
      "../../components/**",
    ],
    message:
      "Lower layers (types, lib, hooks, contexts, proxy, opengraph-image) must not import from components/.",
  },
];

const UPWARD_TYPES_PATTERNS = [
  ...UPWARD_COMPONENT_PATTERNS,
  {
    group: [
      "@/hooks/*",
      "@/hooks/**",
      "@/contexts/*",
      "@/contexts/**",
      "@/app/*",
      "@/app/**",
    ],
    message: "types/ must not depend on hooks/, contexts/, components/, or app/.",
  },
];

const UI_DOMAIN_PATHS = [
  "@/lib/api",
  "@/lib/events",
  "@/lib/eventMeta",
  "@/lib/sites",
  "@/lib/cases",
  "@/lib/sources",
  "@/lib/conflicts",
  "@/lib/search",
  "@/lib/osa",
  "@/lib/approvals",
  "@/lib/approvalRequests",
  "@/lib/organizations",
  "@/lib/users",
  "@/lib/reports",
  "@/lib/notifications",
  "@/lib/admin",
  "@/lib/inviteCodes",
  "@/lib/apiTokens",
  "@/lib/archive",
  "@/lib/archiveImport",
  "@/lib/feed",
  "@/lib/geolocatorCredit",
  "@/hooks/useMutation",
  "@/hooks/useCursorList",
].map((name) => ({
  name,
  message: "components/ui primitives must remain domain-free.",
}));

const UI_DOMAIN_PATTERNS = [
  {
    group: ["@/contexts/*", "@/contexts/**"],
    message: "components/ui primitives must not depend on app contexts.",
  },
  {
    group: ["@/components/records/*", "@/components/records/**"],
    message: "components/ui primitives must not import from components/records/.",
  },
  {
    group: ["@/app/*", "@/app/**", "../../app/*", "../../app/**"],
    message: "components/ui primitives must not import from app/.",
  },
];

const OVERLAY_FORBIDDEN_PATHS = [
  "./VideoPlayer",
  "./MediaLightbox",
  "@/components/ui/VideoPlayer",
  "@/components/ui/MediaLightbox",
].map((name) => ({
  name,
  message: "Overlay and Dialog must not pull VideoPlayer or MediaLightbox into shared bundles.",
}));

const SITE_LAYERS_FORBIDDEN_PATHS = ["./SiteLayers", "@/components/map/SiteLayers"].map((name) => ({
  name,
  message: "Import shared map layer helpers from ./layers instead of ./SiteLayers.",
}));

const NON_EVENT_RECORD_PATTERNS = [
  {
    group: [
      "@/components/event/*",
      "@/components/event/**",
      "@/components/event-form/*",
      "@/components/event-form/**",
      "../event/*",
      "../event/**",
      "../event-form/*",
      "../event-form/**",
      "../../components/event/*",
      "../../components/event/**",
      "../../components/event-form/*",
      "../../components/event-form/**",
    ],
    message:
      "Import shared record UI primitives from @/components/records/ instead of event/ or event-form/.",
  },
];

// A raw element that would bypass the one primitive of its job. Input.tsx owns the native
// fields the primitives wrap.
const RAW_FIELD_RULES = [
  {
    selector: "JSXOpeningElement[name.name='select']",
    message: "Pick from a vocabulary with <OptionSearch>; a position in a list the form holds takes <Select>.",
  },
  {
    selector: "JSXOpeningElement[name.name='textarea']",
    message: "Use <Textarea> from components/ui/Input.tsx.",
  },
  {
    selector:
      "JSXOpeningElement[name.name='input'] > JSXAttribute[name.name='type'][value.value=/^(date|time|datetime-local|month|week)$/]",
    message: "Enter a date, a time or an instant with <DateTimeInput>.",
  },
  {
    selector: "CallExpression[callee.name='confirm'], CallExpression[callee.property.name='confirm'][callee.object.name='window']",
    message: "Confirm a destructive action with <ConfirmButton>, or <ConfirmDialog> when it needs input.",
  },
];

// Locale formatting lives exclusively in src/lib/format.ts so timezone and grouping rules stay consistent.
const LOCALE_FORMAT_RULES = [
  {
    selector: "CallExpression[callee.property.name=/^toLocale(Date|Time)?String$/]",
    message: "Format dates, times and numbers through src/lib/format.ts.",
  },
];

// Every useEffect requires an explicit dependency array (0 or 1 argument is forbidden).
const USE_EFFECT_DEPS_RULES = [
  {
    selector:
      "CallExpression[callee.name='useEffect'][arguments.length<2], CallExpression[callee.object.name='React'][callee.property.name='useEffect'][arguments.length<2]",
    message: "Pass an explicit dependency array to useEffect.",
  },
];

const RAW_FETCH_RULES = [
  {
    selector:
      "CallExpression[callee.name='fetch'], CallExpression[callee.object.name='window'][callee.property.name='fetch'], CallExpression[callee.object.name='globalThis'][callee.property.name='fetch']",
    message: "Route network calls through src/lib/api.ts instead of raw fetch().",
  },
];

const OBJECT_URL_RULES = [
  {
    selector: "CallExpression[callee.property.name='createObjectURL']",
    message: "Use src/lib/files.ts (or MediaManager for staged previews) instead of URL.createObjectURL.",
  },
];

const CLIENT_STORAGE_RULES = [
  {
    selector: "Identifier[name=/^(localStorage|sessionStorage)$/]",
    message: "Use src/lib/clientStorage.ts instead of direct localStorage or sessionStorage access.",
  },
];

const BUTTON_ACTION_RULES = [
  {
    selector:
      "JSXOpeningElement[name.name='Button']:not(:has(JSXAttribute[name.name='icon'])):not(:has(JSXAttribute[name.name='action']))",
    message:
      "Every text <Button> must name an `action` (or `icon` for icon-only buttons). See src/components/ui/Button.tsx.",
  },
  {
    selector:
      "JSXElement:has(> JSXOpeningElement:has(JSXAttribute[name.name='className'] CallExpression[callee.name='buttonClasses']:not(:has(Property[key.name='icon'][value.value=true])))):not(:has(JSXOpeningElement[name.name='ActionIcon']))",
    message:
      "Every text link or element styled with buttonClasses must include <ActionIcon> (or pass `{ icon: true }`). See src/components/ui/Button.tsx.",
  },
];

const restrictSyntax = (...groups) => ({
  "no-restricted-syntax": ["error", ...groups.flat()],
});

const REMOVAL_MESSAGE =
  "A removal takes ACTION_ICONS.remove (a cross that acts at once) or ACTION_ICONS.delete (a trash behind <ConfirmButton>). See docs/design.md, Destructive actions.";

const config = [
  // Top-level ignores. Mirrors the implicit exclusions that
  // `next lint` used to apply (the script swapped to `eslint .` in
  // the migration, so we re-declare them here). `.next/` and `out/`
  // are build artefacts; `node_modules/` is third-party;
  // `tsconfig.tsbuildinfo` is TypeScript's incremental-build cache
  // and lints as JSON-with-a-quirk that ESLint chokes on.
  {
    ignores: [
      ".next/",
      "out/",
      "node_modules/",
      "next-env.d.ts",
      "tsconfig.tsbuildinfo",
    ],
  },
  ...nextCoreWebVitals,
  {
    // Downgrade `react-hooks/set-state-in-effect` from error to warning.
    // The Next 16 preset adds this rule as an error; it flags ~15 useEffect
    // sites that set state inside the effect (auth gating, data-load
    // bootstrap, etc.) — all idiomatic React 18 patterns. Refactoring them
    // to compute-at-render or move-to-event-handler is meaningful work and
    // doesn't belong in the same PR as the framework bump. Tracked in
    // issue #475.
    rules: {
      "react-hooks/set-state-in-effect": "warn",
    },
  },
  {
    rules: restrictImports(),
  },
  {
    files: ["src/**/*.{ts,tsx}"],
    rules: restrictSyntax(
      RAW_FIELD_RULES,
      LOCALE_FORMAT_RULES,
      USE_EFFECT_DEPS_RULES,
      RAW_FETCH_RULES,
      OBJECT_URL_RULES,
      CLIENT_STORAGE_RULES,
      BUTTON_ACTION_RULES,
    ),
  },
  {
    files: ["src/types/**/*.{ts,tsx}"],
    rules: restrictImports({ patterns: UPWARD_TYPES_PATTERNS }),
  },
  {
    files: [
      "src/lib/**/*.{ts,tsx}",
      "src/hooks/**/*.{ts,tsx}",
      "src/contexts/**/*.{ts,tsx}",
      "src/proxy.ts",
      "src/app/**/opengraph-image.tsx",
    ],
    rules: restrictImports({ patterns: UPWARD_COMPONENT_PATTERNS }),
  },
  {
    files: [
      "src/components/sites/**/*.{ts,tsx}",
      "src/components/cases/**/*.{ts,tsx}",
      "src/components/sources/**/*.{ts,tsx}",
      "src/components/organizations/**/*.{ts,tsx}",
      "src/app/sites/**/*.{ts,tsx}",
      "src/app/cases/**/*.{ts,tsx}",
      "src/app/organizations/**/*.{ts,tsx}",
    ],
    rules: restrictImports({ patterns: NON_EVENT_RECORD_PATTERNS }),
  },
  {
    files: ["src/components/ui/**/*.{ts,tsx}"],
    ignores: ["**/*.test.*"],
    rules: restrictImports({
      paths: UI_DOMAIN_PATHS,
      patterns: UI_DOMAIN_PATTERNS,
    }),
  },
  {
    // The cross where it closes or marks a state and removes nothing: the drawer's, the
    // map panel's, the overlay's, the dialog's close, a failed step, the closed status badge.
    files: [
      "src/components/Sidebar.tsx",
      "src/components/event/StatusBadge.tsx",
      "src/components/map/MapSidePanel.tsx",
    ],
    rules: restrictImports({ removalNames: X_ALLOWED_REMOVAL_ICONS }),
  },
  {
    files: ["src/components/ui/ProgressSteps.tsx"],
    rules: restrictImports({
      removalNames: X_ALLOWED_REMOVAL_ICONS,
      paths: UI_DOMAIN_PATHS,
      patterns: UI_DOMAIN_PATTERNS,
    }),
  },
  {
    files: ["src/components/ui/Overlay.tsx", "src/components/ui/Dialog.tsx"],
    rules: restrictImports({
      removalNames: X_ALLOWED_REMOVAL_ICONS,
      paths: [...UI_DOMAIN_PATHS, ...OVERLAY_FORBIDDEN_PATHS],
      patterns: UI_DOMAIN_PATTERNS,
    }),
  },
  {
    // The one home of the removal icons.
    files: ["src/components/ui/Button.tsx"],
    rules: restrictImports({
      removalNames: [],
      paths: UI_DOMAIN_PATHS,
      patterns: UI_DOMAIN_PATTERNS,
    }),
  },
  {
    files: [
      "src/components/map/CoordinateGrid.tsx",
      "src/components/map/PointMap.tsx",
      "src/components/map/SiteMap.tsx",
    ],
    rules: restrictImports({ paths: SITE_LAYERS_FORBIDDEN_PATHS }),
  },
  {
    // Intentional direct fetch sites (API transport, external media/map fetches, OG server reads).
    files: [
      "src/lib/api.ts",
      "src/components/ui/MediaDownloadButton.tsx",
      "src/components/map/mapAssets.ts",
      "src/components/map/gibs.ts",
      "src/app/_og/data.ts",
    ],
    rules: restrictSyntax(
      RAW_FIELD_RULES,
      LOCALE_FORMAT_RULES,
      USE_EFFECT_DEPS_RULES,
      OBJECT_URL_RULES,
      CLIENT_STORAGE_RULES,
      BUTTON_ACTION_RULES,
    ),
  },
  {
    // The one home of locale date, time and number formatting.
    files: ["src/lib/format.ts"],
    rules: restrictSyntax(
      RAW_FIELD_RULES,
      USE_EFFECT_DEPS_RULES,
      RAW_FETCH_RULES,
      OBJECT_URL_RULES,
      CLIENT_STORAGE_RULES,
      BUTTON_ACTION_RULES,
    ),
  },
  {
    // Blob downloads live in src/lib/files.ts.
    files: ["src/lib/files.ts"],
    rules: restrictSyntax(
      RAW_FIELD_RULES,
      LOCALE_FORMAT_RULES,
      USE_EFFECT_DEPS_RULES,
      RAW_FETCH_RULES,
      CLIENT_STORAGE_RULES,
      BUTTON_ACTION_RULES,
    ),
  },
  {
    // Dedicated client storage helpers.
    files: [
      "src/lib/clientStorage.ts",
      "src/lib/session.ts",
      "src/lib/cases.ts",
      "src/lib/navigation.ts",
    ],
    rules: restrictSyntax(
      RAW_FIELD_RULES,
      LOCALE_FORMAT_RULES,
      USE_EFFECT_DEPS_RULES,
      RAW_FETCH_RULES,
      OBJECT_URL_RULES,
      BUTTON_ACTION_RULES,
    ),
  },
  {
    // Staged file previews create and revoke object URLs per selected media file.
    files: ["src/components/records/MediaManager.tsx"],
    rules: restrictSyntax(
      RAW_FIELD_RULES,
      LOCALE_FORMAT_RULES,
      USE_EFFECT_DEPS_RULES,
      RAW_FETCH_RULES,
      CLIENT_STORAGE_RULES,
      BUTTON_ACTION_RULES,
    ),
  },
  {
    // The one home of the native fields.
    files: ["src/components/ui/Input.tsx"],
    rules: restrictSyntax(
      LOCALE_FORMAT_RULES,
      USE_EFFECT_DEPS_RULES,
      RAW_FETCH_RULES,
      OBJECT_URL_RULES,
      CLIENT_STORAGE_RULES,
      BUTTON_ACTION_RULES,
    ),
  },
  {
    // Remaining intentional sessionStorage and first-paint cache access sites.
    files: ["src/components/ui/GraphicContentGate.tsx", "src/app/layout.tsx"],
    rules: restrictSyntax(
      RAW_FIELD_RULES,
      LOCALE_FORMAT_RULES,
      USE_EFFECT_DEPS_RULES,
      RAW_FETCH_RULES,
      OBJECT_URL_RULES,
      BUTTON_ACTION_RULES,
    ),
  },
  {
    // Tests may assert locale formatting, client storage, object URLs, and raw fetch stubs while
    // keeping native field and effect rules active.
    files: ["**/*.test.*"],
    rules: restrictSyntax(RAW_FIELD_RULES, USE_EFFECT_DEPS_RULES),
  },
  {
    // Test stubs that stand in for an editor or client storage fixtures.
    files: ["src/test/**"],
    rules: restrictSyntax(USE_EFFECT_DEPS_RULES),
  },
];

export default config;
