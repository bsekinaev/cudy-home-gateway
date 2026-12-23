#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <sched.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <unistd.h>
static void fail(const char *s){perror(s);exit(2);}
static socklen_t address(struct sockaddr_storage *s,int family,const char *ip,int port){memset(s,0,sizeof(*s)); if(family==AF_INET){struct sockaddr_in *v=(void*)s;v->sin_family=family;v->sin_port=htons(port);if(inet_pton(family,ip,&v->sin_addr)!=1)exit(2);return sizeof(*v);} struct sockaddr_in6 *v=(void*)s;v->sin6_family=family;v->sin6_port=htons(port);if(inet_pton(family,ip,&v->sin6_addr)!=1)exit(2);return sizeof(*v);}
static int marker_valid(const char *m,size_t n){if(n==0||n>40)return 0;for(size_t i=0;i<n;i++)if(!((m[i]>='a'&&m[i]<='z')||(m[i]>='0'&&m[i]<='9')||m[i]=='-'))return 0;return 1;}
static size_t dns_query(unsigned char *b,const char *m,int family){size_t n=strlen(m);if(!marker_valid(m,n))exit(2);memset(b,0,512);unsigned id=0x5a77;for(size_t i=0;i<n;i++)id=id*31+(unsigned char)m[i];b[0]=id>>8;b[1]=id;b[2]=1;b[5]=1;b[12]=n;memcpy(b+13,m,n);size_t x=13+n;unsigned char suffix[]={3,'l','a','b',7,'i','n','v','a','l','i','d',0,0,(family==AF_INET?1:28),0,1};memcpy(b+x,suffix,sizeof(suffix));return x+sizeof(suffix);}
static int dns_marker(const unsigned char *b,size_t n,char *marker,int family){if(n<32||b[2]!=1||b[3]||b[4]||b[5]!=1||b[6]||b[7]||b[8]||b[9]||b[10]||b[11])return 0;size_t l=b[12];if(l>40||13+l+17!=n||!marker_valid((const char*)b+13,l))return 0;memcpy(marker,b+13,l);marker[l]=0;unsigned char q[512];size_t z=dns_query(q,marker,family);return z==n&&!memcmp(q,b,n);}
static size_t dns_answer(unsigned char *b,size_t n,int family){b[2]=0x85;b[3]=0x80;b[7]=1;unsigned char head[]={0xc0,0x0c,0,(family==AF_INET?1:28),0,1,0,0,0,0,0,(family==AF_INET?4:16)};memcpy(b+n,head,sizeof(head)); n+=sizeof(head);const char *addr=family==AF_INET?"192.0.2.88":"2001:db8:88::88";if(inet_pton(family,addr,b+n)!=1)exit(2);return n+(family==AF_INET?4:16);}
int main(int argc,char **argv){setvbuf(stdout,NULL,_IOLBF,0);if(argc==2&&!strcmp(argv[1],"hold")){if(unshare(CLONE_NEWNET))fail("unshare");printf("READY\n");while(1)pause();}
 if(argc>=4&&!strcmp(argv[1],"enter")){char path[100];snprintf(path,sizeof(path),"/proc/%s/ns/net",argv[2]);int fd=open(path,O_RDONLY|O_CLOEXEC);if(fd<0)fail("open netns");if(setns(fd,CLONE_NEWNET))fail("setns");close(fd);execvp(argv[3],&argv[3]);fail("exec");}
 if(argc<6) return 2;
 int family=!strcmp(argv[2],"4")?AF_INET:AF_INET6;int dns=!strcmp(argv[3],"dns");int port=dns?53:19000;
 int fd=socket(family,SOCK_DGRAM,0);if(fd<0)fail("socket");struct sockaddr_storage local,peer; socklen_t len=address(&local,family,argv[4],!strcmp(argv[1],"listen")?port:0);if(bind(fd,(void*)&local,len))fail("bind");
 if(!strcmp(argv[1],"listen")){printf("READY %s %s %s\n",argv[5],argv[2],argv[3]);for(;;){unsigned char b[512];socklen_t pl=sizeof(peer);ssize_t n=recvfrom(fd,b,sizeof(b)-1,0,(void*)&peer,&pl);if(n<0){if(errno==EINTR)continue;fail("recvfrom");}char marker[64];size_t response=(size_t)n;if(dns){if(!dns_marker(b,n,marker,family)){puts("INVALID_DNS");continue;}response=dns_answer(b,n,family);}else{if(!marker_valid((const char*)b,n)){puts("INVALID_DATA");continue;}memcpy(marker,b,n);marker[n]=0;}printf("RX %s %s %s %s\n",argv[5],argv[2],argv[3],marker);if(sendto(fd,b,response,0,(void*)&peer,pl)!=(ssize_t)response)fail("reply");}}
 if(strcmp(argv[1],"send")||argc!=7)return 2;
 socklen_t pl=address(&peer,family,argv[5],port);if(connect(fd,(void*)&peer,pl))fail("connect");const char *marker=argv[6];size_t mlen=strlen(marker);if(!marker_valid(marker,mlen))return 2;unsigned char b[512],r[512];size_t n=dns?dns_query(b,marker,family):mlen;if(!dns)memcpy(b,marker,n);if(send(fd,b,n,0)!=(ssize_t)n)fail("send");printf("TX %s %s %s\n",argv[2],argv[3],marker);struct pollfd p={fd,POLLIN,0};int ready=poll(&p,1,650);if(ready<0)fail("poll");if(ready==0){printf("TIMEOUT %s %s %s\n",argv[2],argv[3],marker);return 1;}ssize_t z=recv(fd,r,sizeof(r),0);if(z<0)fail("recv");if(dns){size_t a=dns_answer(b,n,family);if(z!=(ssize_t)a||memcmp(b,r,a))return 2;}else if(z!=(ssize_t)n||memcmp(b,r,n))return 2;printf("REPLY %s %s %s\n",argv[2],argv[3],marker);return 0;
}
