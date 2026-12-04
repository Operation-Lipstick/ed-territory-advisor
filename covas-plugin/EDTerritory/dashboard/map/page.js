// Standalone map page: the same map the dashboard shows, filling the window.
import { mount } from '/map/map.js';
window.edmap = mount(document.getElementById('map-root'), { standalone: true });
