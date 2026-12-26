import { mount } from 'svelte'
import '@fontsource-variable/figtree/wght.css'
import '@fontsource-variable/fraunces/wght.css'
import App from './App.svelte'
import './style.css'

mount(App, { target: document.getElementById('app')! })
