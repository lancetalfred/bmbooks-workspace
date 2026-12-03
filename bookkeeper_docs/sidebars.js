// @ts-check

/** @type {import('@docusaurus/plugin-content-docs').SidebarsConfig} */
const sidebars = {
  mainSidebar: [
    'intro',
    'louisa-guide',
    'bookkeeper-window',
    {
      type: 'category',
      label: 'Sync',
      items: [
        'sync/how-it-works',
        'sync/outbound',
        'sync/order-fulfillment',
      ],
    },
    'troubleshooting',
    'glossary',
  ],
};

export default sidebars;
