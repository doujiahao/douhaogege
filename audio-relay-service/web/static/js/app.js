const { createApp } = Vue;

createApp({
  data() {
    return {
      currentView: 'dashboard',
      wsConnected: false,
      ws: null,
      stats: {
        activeCalls: 0,
        totalCalls: 0,
        successRate: 99.2,
        audioSegments: 0
      },
      activeCalls: [],
      searchQuery: '',
      statusFilter: 'all',
      config: {
        exchange: {
          type: 'freeswitch',
          host: '127.0.0.1',
          port: 8021,
          rtmp_host: '127.0.0.1'
        },
        middleware: {
          url: 'http://localhost:8080/api',
          timeout: 30
        }
      },
      audioConfig: {
        energy_threshold: 600,
        silence_timeout: 1.5,
        vad_aggressiveness: 3
      }
    };
  },
  computed: {
    filteredCalls() {
      // 实现通话列表过滤逻辑
      return this.activeCalls.filter(call => {
        // 方向过滤
        if (this.statusFilter !== 'all') {
          if (this.statusFilter === 'active' && call.duration > 0) {
            return false;
          }
          if (this.statusFilter === 'ended' && call.duration === 0) {
            return false;
          }
        }

        // 搜索过滤
        if (this.searchQuery) {
          const query = this.searchQuery.toLowerCase();
          const matches = [
            call.call_id || '',
            call.caller_number || '',
            call.callee_number || '',
            call.direction || ''
          ].some(field => field.toLowerCase().includes(query));
          return matches;
        }
        return true;
      });
    }
  },
  mounted() {
    this.connectWebSocket();
    this.loadInitialData();
    // 启动通话时长更新定时器
    setInterval(() => {
      const now = Date.now() / 1000;
      this.activeCalls.forEach(call => {
        if (call.duration === 0 && call.start_time) {
          call.duration = Math.floor(now - call.start_time);
        }
      });
    }, 1000);
  },
  methods: {
    async connectWebSocket() {
      try {
        console.log('尝试连接 WebSocket: ws://localhost:9877');
        this.ws = new WebSocket('ws://localhost:9877');

        this.ws.onopen = () => {
          console.log('WebSocket 连接成功');
          this.wsConnected = true;

          // 订阅事件
          const subscribeMsg = JSON.stringify({
            action: 'subscribe',
            events: ['call_started', 'call_ended', 'audio_segment', 'stats_update']
          });
          this.ws.send(subscribeMsg);
          console.log('发送订阅消息:', subscribeMsg);
        };

        this.ws.onmessage = (event) => {
          console.log('收到 WebSocket 消息:', event.data);
          const msg = JSON.parse(event.data);
          this.handleEvent(msg);
        };

        this.ws.onclose = () => {
          console.log('WebSocket 已断开');
          this.wsConnected = false;
          // 重连
          setTimeout(() => this.connectWebSocket(), 5000);
        };

        this.ws.onerror = (error) => {
          console.error('WebSocket 错误:', error);
        };
      } catch (error) {
        console.error('WebSocket 连接失败:', error);
        // 重连
        setTimeout(() => this.connectWebSocket(), 5000);
      }
    },

    handleEvent(msg) {
      console.log(`收到事件: ${msg.type}`, msg);

      switch (msg.type) {
        case 'call_started':
          this.activeCalls.push({
            call_id: msg.data.call_id,
            direction: msg.data.direction,
            caller_number: msg.data.caller_number || '',
            callee_number: msg.data.callee_number || '',
            start_time: Date.now() / 1000,
            duration: 0
          });
          this.stats.totalCalls++;
          this.stats.activeCalls = this.activeCalls.length;
          console.log(`通话开始，当前活跃数: ${this.activeCalls.length}`);
          break;

        case 'call_ended':
          const idx = this.activeCalls.findIndex(c => c.call_id === msg.data.call_id);
          if (idx !== -1) {
            this.activeCalls[idx].duration = msg.data.duration || 0;
            this.activeCalls[idx].end_time = Date.now() / 1000;
          }
          this.stats.activeCalls = this.activeCalls.filter(c => c.duration === 0).length;
          break;

        case 'audio_segment':
          this.stats.audioSegments++;
          break;

        case 'stats_update':
          this.stats = { ...this.stats, ...msg.data };
          break;
      }
    },

    async loadInitialData() {
      // 加载初始数据
      try {
        const response = await fetch('/api/v1/stats');
        if (response.ok) {
          this.stats = await response.json();
        }

        const callsResponse = await fetch('/api/v1/calls/active');
        if (callsResponse.ok) {
          const data = await callsResponse.json();
          this.activeCalls = data.calls || [];
          this.stats.activeCalls = data.count || 0;
        }

        const configResponse = await fetch('/api/v1/config');
        if (configResponse.ok) {
          this.config = await configResponse.json();
        }

        const audioConfigResponse = await fetch('/api/v1/audio/config');
        if (audioConfigResponse.ok) {
          this.audioConfig = await audioConfigResponse.json();
        }
      } catch (error) {
        console.error('加载初始数据失败:', error);
      }
    },

    formatDuration(seconds) {
      if (!seconds) return '0:00';
      const min = Math.floor(seconds / 60);
      const sec = Math.floor(seconds % 60);
      return `${min}:${sec.toString().padStart(2, '0')}`;
    },

    formatTime(timestamp) {
      if (!timestamp) return '-';
      const date = new Date(timestamp);
      const hours = date.getHours().toString().padStart(2, '0');
      const minutes = date.getMinutes().toString().padStart(2, '0');
      const seconds = date.getSeconds().toString().padStart(2, '0');
      return `${hours}:${minutes}:${seconds}`;
    },

    async hangupCall(callId) {
      if (!confirm('确定要挂断此通话吗？')) return;

      try {
        const response = await fetch('/api/v1/calls/action', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json'
          },
          body: JSON.stringify({
            call_id: callId,
            action: 'hangup'
          })
        });

        if (response.ok) {
          alert('通话已挂断');
        } else {
          alert('挂断失败');
        }
      } catch (error) {
        console.error('挂断失败:', error);
        alert('挂断失败');
      }
    },

    async testConnection(type) {
      try {
        let response;
        if (type === 'exchange') {
          // 交换系统连接测试（需要后端支持）
          response = await fetch('/api/v1/exchange/test', {
            method: 'POST'
          });
        } else if (type === 'middleware') {
          const url = this.config.middleware.url.replace('/api', '/health');
          response = await fetch(url);
        }

        if (response && response.ok) {
          alert('连接测试成功！');
        } else {
          alert('连接测试失败');
        }
      } catch (error) {
        console.error('连接测试失败:', error);
        alert('连接测试失败');
      }
    },

    async saveConfig(section) {
      try {
        const response = await fetch('/api/v1/config', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json'
          },
          body: JSON.stringify({
            section: section,
            params: this.config[section]
          })
        });

        if (response.ok) {
          alert('配置已保存');
        } else {
          alert('保存失败');
        }
      } catch (error) {
        console.error('保存配置失败:', error);
        alert('保存失败');
      }
    },

    async updateAudioConfig() {
      // 实时更新（不需要等待响应）
      fetch('/api/v1/audio/config', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json'
        },
        body: JSON.stringify(this.audioConfig)
      }).catch(error => {
        console.error('更新音频配置失败:', error);
      });
    },

    async saveAudioConfig() {
      try {
        const response = await fetch('/api/v1/audio/config', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json'
          },
          body: JSON.stringify(this.audioConfig)
        });

        if (response.ok) {
          alert('音频配置已保存');
        } else {
          alert('保存失败');
        }
      } catch (error) {
        console.error('保存音频配置失败:', error);
        alert('保存失败');
      }
    },

    resetAudioConfig() {
      this.audioConfig = {
        energy_threshold: 600,
        silence_timeout: 1.5,
        vad_aggressiveness: 3
      };
    }
  }
}).mount('#app');
