/* Read-only, feature-detected WebMCP tools for Vertex Seven public pages.
 * Progressive enhancement (W3C WebML CG draft): cleanly no-ops when absent.
 * Exposes public product navigation and pricing summaries only; never private data.
 */
(function () {
  "use strict";

  var mc =
    (typeof document !== "undefined" && document.modelContext) ||
    (typeof navigator !== "undefined" && navigator.modelContext) ||
    null;

  if (!mc || typeof mc.registerTool !== "function") {
    return;
  }

  var ALLOWED_TOPICS = {
    demo: true,
    pricing: true,
    whatsapp: true,
    phone: true,
    integrations: true,
    security: true,
    setup: true,
    comparison: true,
  };

  var ALLOWED_PLANS = {
    starter: true,
    business: true,
    scale: true,
  };

  var PUBLIC_PAGES = [
    { path: "/", title: "Vertex Seven Home" },
    { path: "/about", title: "About Vertex Seven" },
    { path: "/pricing", title: "V7 Agents Pricing" },
    { path: "/ai-usage-pricing", title: "AI Budget Usage Rates" },
    { path: "/faqs", title: "V7 Agents FAQs" },
    { path: "/guides/getting-started", title: "Setup Guide" },
    { path: "/guides/choosing-a-website-chatbot", title: "Website Chatbot Buying Guide" },
    { path: "/integrations", title: "Integrations" },
    { path: "/security", title: "Security & Data Handling" },
    { path: "/guides/business-knowledge", title: "Business Knowledge Guide" },
    { path: "/guides/business-use-cases", title: "Business Use Cases" },
    { path: "/solutions/website-chatbot", title: "Website Chatbot" },
    { path: "/solutions/ai-chatbot-software", title: "AI Chatbot Software" },
    { path: "/solutions/sales-chatbot", title: "Sales Chatbot" },
    { path: "/solutions/customer-support-chatbot", title: "Customer Support Chatbot" },
    { path: "/solutions/ai-lead-generation-software", title: "AI Lead Generation Software" },
    { path: "/solutions/conversational-ai-platform", title: "Conversational AI Platform" },
    { path: "/solutions/branded-website-chat-widget", title: "Branded Website Chat Widget" },
    { path: "/solutions/ai-product-recommendation-chatbot", title: "AI Product Recommendation Chatbot" },
    { path: "/contact", title: "Contact & Demo Enquiries" },
    { path: "/llms.txt", title: "LLMs.txt Summary" },
  ];

  var controller = typeof AbortController !== "undefined" ? new AbortController() : null;
  var registerOptions = controller ? { signal: controller.signal } : undefined;

  function textResult(payload) {
    return {
      content: [
        {
          type: "text",
          text: typeof payload === "string" ? payload : JSON.stringify(payload),
        },
      ],
    };
  }

  function extractPlansSection(llmsText) {
    var marker = "## Current Plans (GBP)";
    var start = llmsText.indexOf(marker);
    if (start === -1) {
      return "";
    }
    var rest = llmsText.slice(start + marker.length);
    var nextHeading = rest.indexOf("\n## ");
    return (nextHeading === -1 ? rest : rest.slice(0, nextHeading)).trim();
  }

  function safeRegister(toolDef) {
    try {
      var res = registerOptions ? mc.registerTool(toolDef, registerOptions) : mc.registerTool(toolDef);
      if (res && typeof res.catch === "function") {
        res.catch(function () {});
      }
    } catch (_err) {
      // Ignore incompatible draft implementations without breaking page UX.
    }
  }

  safeRegister({
    name: "v7_get_plans",
    title: "Get V7 Agents public plans",
    description:
      "Read Vertex Seven's live public V7 Agents subscription plans, channels, optional setup assistance, and prepaid AI credit summary.",
    inputSchema: {
      type: "object",
      properties: {},
      additionalProperties: false,
    },
    annotations: { readOnlyHint: true },
    execute: function () {
      var origin = window.location.origin;
      return fetch("/llms.txt", { headers: { Accept: "text/plain" }, credentials: "omit" })
        .then(function (resp) {
          if (!resp.ok) {
            throw new Error("llms_unavailable");
          }
          return resp.text();
        })
        .then(function (body) {
          var plansSummary = extractPlansSection(body);
          return textResult({
            pricingUrl: origin + "/pricing",
            aiUsagePricingUrl: origin + "/ai-usage-pricing",
            summary: plansSummary || "See " + origin + "/pricing for current GBP plans.",
          });
        })
        .catch(function () {
          return textResult({
            pricingUrl: origin + "/pricing",
            aiUsagePricingUrl: origin + "/ai-usage-pricing",
            summary: "Visit /pricing and /ai-usage-pricing for current GBP plans and rates.",
          });
        });
    },
  });

  safeRegister({
    name: "v7_list_pages",
    title: "List Vertex Seven public pages",
    description:
      "List public Vertex Seven marketing, pricing, solution, guide, and discovery URLs.",
    inputSchema: {
      type: "object",
      properties: {},
      additionalProperties: false,
    },
    annotations: { readOnlyHint: true },
    execute: function () {
      var origin = window.location.origin;
      var seen = {};
      var pages = [];
      for (var i = 0; i < PUBLIC_PAGES.length; i += 1) {
        var entry = PUBLIC_PAGES[i];
        seen[entry.path] = true;
        pages.push({ path: entry.path, url: origin + entry.path, title: entry.title });
      }
      var compareLinks = document.querySelectorAll('a[href^="/compare/"]');
      for (var j = 0; j < compareLinks.length; j += 1) {
        var href = compareLinks[j].getAttribute("href") || "";
        if (href && !seen[href]) {
          seen[href] = true;
          pages.push({
            path: href,
            url: origin + href,
            title: (compareLinks[j].textContent || "").trim() || href,
          });
        }
      }
      return Promise.resolve(textResult({ pages: pages }));
    },
  });

  safeRegister({
    name: "v7_navigate_to_contact",
    title: "Get Vertex Seven contact page URL",
    description:
      "Build a public Vertex Seven contact enquiry URL with an optional allowlisted topic and plan. Does not submit any form; the user reviews and submits their enquiry directly.",
    inputSchema: {
      type: "object",
      properties: {
        topic: {
          type: "string",
          enum: ["demo", "pricing", "whatsapp", "phone", "integrations", "security", "setup", "comparison"],
          description: "Optional enquiry topic.",
        },
        plan: {
          type: "string",
          enum: ["starter", "business", "scale"],
          description: "Optional plan of interest.",
        },
      },
      additionalProperties: false,
    },
    annotations: { readOnlyHint: true },
    execute: function (input) {
      var args = input && typeof input === "object" ? input : {};
      var params = [];
      if (typeof args.topic === "string" && ALLOWED_TOPICS[args.topic.toLowerCase()]) {
        params.push("topic=" + encodeURIComponent(args.topic.toLowerCase()));
      }
      if (typeof args.plan === "string" && ALLOWED_PLANS[args.plan.toLowerCase()]) {
        params.push("plan=" + encodeURIComponent(args.plan.toLowerCase()));
      }
      var path = "/contact" + (params.length ? "?" + params.join("&") : "");
      return Promise.resolve(
        textResult({
          url: window.location.origin + path,
          path: path,
          note: "Open this page so the user can review details and submit the enquiry form themselves.",
        })
      );
    },
  });

  if (controller) {
    window.addEventListener("pagehide", function () {
      controller.abort();
    });
  }
})();
