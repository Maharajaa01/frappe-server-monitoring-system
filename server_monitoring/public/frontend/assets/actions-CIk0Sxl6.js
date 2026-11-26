import{g as a,j as t}from"./index-B_Lz57wh.js";const s={clear_cache:{label:"Clear cache",confirm:e=>`Clear the cache of ${e}?

People stay signed in. The next few page loads on that site are slower while the cache refills.`,asked:"Cache clear requested. The agent runs it within about 20 seconds."},restart_web:{label:"Restart",confirm:e=>`Restart the web workers?

Frappe has no restart for a single site: ${e} shares its web workers with every other site on this server, so all of them are restarted.

It is a graceful restart. Requests in progress finish first, and pages may be slow for a few seconds afterwards.`,asked:"Restart requested. The agent runs it within about 20 seconds."}};async function i(e,r){if(!confirm(s[r].confirm(e)))return!1;try{return await a("actions.request_action",{site:e,action:r},!0),t(s[r].asked),!0}catch{return t(r==="restart_web"?"Not requested. A restart is already under way or was done in the last two minutes.":"Not requested. A cache clear is already under way for this site."),!1}}export{i as r};
