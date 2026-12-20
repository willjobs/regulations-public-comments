# Public Comment Explorer · Phase 2

The Svelte, TypeScript and Vite site is a static preview. It includes a fictional drinking water docket, local comment imports, and simulated API and analysis stages. The existing Python downloader continues to run independently.

## Run and verify

Use Node 24, matching CI.

```sh
cd web
npm ci
npm run dev
npm run lint
npm run format:check
npm run check
npm test
npx playwright install chromium
npm run test:e2e
npm run build
npm run preview
```

The browser suite serves the production build at `/regulations-public-comments/explorer/` and tests desktop and 390px mobile widths. Set `EXPLORER_CHROMIUM` to use an installed Chromium binary. Set `EXPLORER_SCREENSHOTS` to an absolute directory to capture the entry screen, four analysis views, and mobile and error states. The production output in `dist/` uses relative asset URLs and can be served from a subdirectory by any static HTTP server.

## Explore the fixture

Open the example and choose **View 16 submissions** from the Overview finding. You can read the representative comment and browse the matching submissions in **Repeated messages**. Use **Filter by this group** to apply it across views or **View group activity** to see its timeline. In Topics, select a map point or open its keyboard-accessible message list. In Comments, try **bill assistance** in Smart mode or **budget worksheet** in Exact mode to find a matching member of the largest group.

The example covers 40 fictional submissions across two fictional documents. Three lack inline text. The supplied group and topic memberships, map coordinates, and ranked Smart results are illustrative. A map point represents one distinct message. Topic counts can use distinct messages or individual submissions. Filters intersect, with one value per category. Date bins use inclusive UTC dates. Inspecting a group, topic or message leaves the shared filters in place. Use the explicit filter action to apply an inspection across views. Group and topic rankings retain their comparison basis across their own filter. The timeline keeps other dates visible when a date is selected. Dataset downloads use shared filters or all loaded records. Search downloads contain the exact returned rows in the displayed order, including grouped members. Partial downloads are labeled on screen and in their filenames.

## Import and collection

CSV supports downloader header/detail columns and compatible bulk comment files with normalized column names. JSON supports arrays of comment rows, JSON:API comment resources, and Phase 1 schema 1.0 datasets (including the `dataset` envelope in `examples/analytics/synthetic.json`). The downloader exposes JSON resources but documents CSV and SQLite as its native export formats. The preview also exports a JSON row array. Duplicate IDs merge populated fields, missing IDs are reported, and attachments are represented by known counts and official links. Official comment links are derived only for conventional Regulations.gov comment IDs. Quoted multiline CSV fields are handled by Papa Parse. CSV export escapes spreadsheet formulas.

Use the Resolve record form to simulate a bounded collection and try offline, rate limit, and model unavailable states. Docket/document references are parsed locally. Titles and collection counts come from the preview. Pause and resume operate within the session. Mock key validation checks format and discards the entered value. An explicit opt-in remembers a simulated connection marker in local storage.

## Phase 3 contract

`src/contracts.ts` defines the provisional adapter, normalized records, dataset metadata, and progress, stage and error events. `src/adapter.ts` is the mock implementation and `src/fixture.ts` supplies its preassigned analytics. `src/files.ts` owns local parsing and export. `src/selectors.ts` derives presentation counts and subsets. Canvas draws the supplied points and the timeline uses CSS stacked bars with a date-count table. No plotting dependency is required.

Phase 1 publishes the versioned `Dataset`, `Comment`, `DuplicateResult`, `TopicResult`, and `ProjectionResult` contracts. The UI uses separate stable group and representative IDs. Phase 3 can join duplicate `record_ids`, topic assignments, and projection `record_id` into the UI's message entries. Normalize coordinates against the full projection once and supply coverage and source metadata. The fixture treats each repeated-text group as a single analytical message. Keep group, topic and projection assignments stable when filtering. Wire real key validation and official API requests in the integration layer, with credentials held in memory by default and sent only in the official API request header. Provide actual search query results, coverage metadata, and resumable collection state from that layer. Local imports support reading and exact search now. Their analytics depend on the Phase 3 worker.
