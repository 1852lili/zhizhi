# Frontend Directory

```text
frontend/
├── 01_technical_search/
│   ├── search-client.js
│   └── papers.json
├── 02_literature_analysis/
│   ├── 02_01_chat/
│   │   └── chat-renderer.js
│   ├── 02_02_paper_analysis/
│   │   ├── paper-reader.js
│   │   └── paper-reader.css
│   └── 02_03_multi_paper_discussion/
│       ├── field-discussion.js
│       └── field-model-comparison.js
├── 03_field_landscape/
│   ├── field-landscape.js
│   ├── field-landscape.css
│   └── field-landscape-export.js
├── assets/
├── index.html
├── app.js
├── auth.js
├── home.css
└── styles.css
```

`index.html` and `app.js` provide the page shell, navigation, workspace state and integration between features. Feature-specific modules are loaded before `app.js`.
